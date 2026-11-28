"""班委网站视图：登录会话 + CSRF；每个读写操作均从授权班级范围查询，越权 404。"""


from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.db.models import Count, Q
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from apps.console import selectors
from apps.console.campus import home
from apps.console.forms import ManualMarkForm, NoticeActionForm, RosterImportForm
from apps.console.models import PushDevice
from apps.roster.csv_import import RosterFormatError, commit_roster, parse_roster_csv
from apps.roster.models import Membership, Team
from apps.roster.permissions import can_manage_class, can_remind, is_admin
from apps.roster.selectors import active_class_plan, team_of
from apps.workflows import class_actions
from apps.workflows.followups import RemindError, remind_notice
from apps.workflows.revise_notice import ReviseError, revise_notice


def login_view(request):
    if request.user.is_authenticated:
        return home(request.user)
    error = ""
    if request.method == "POST":
        user = authenticate(
            request,
            username=request.POST.get("username", ""),
            password=request.POST.get("password", ""),
        )
        if user is not None:
            login(request, user)
            return home(user)
        error = "用户名或密码不正确"
    return render(request, "console/login.html", {"error": error})


@require_POST
@login_required
def logout_view(request):
    PushDevice.objects.filter(user=request.user, pk=request.session.get("push_device")).delete()
    logout(request)
    return redirect("console-login")


@login_required
def overview(request):
    classes = selectors.list_authorized_classes(request.user)
    classes = classes.annotate(open_tasks=Count("assignment", filter=Q(
        assignment__done_at__isnull=True, assignment__revoked_at__isnull=True, assignment__notice__status="active"
    )))
    return render(request, "console/overview.html",
                  {"classes": classes, "is_admin": is_admin(request.user)})


@login_required
def roster_page(request, class_id):
    classroom = selectors.get_authorized_class(request.user, class_id)
    memberships = list(
        Membership.objects.filter(classroom=classroom, active=True).select_related("student__web_user").order_by("student__student_no")
    )
    plan = active_class_plan(classroom)
    for m in memberships:
        team = team_of(m, plan) if plan is not None else None
        m.team_name = team.name if team is not None else ""
    return render(
        request,
        "console/roster.html",
        {
            "classroom": classroom,
            "memberships": memberships,
            "can_manage": can_manage_class(request.user, classroom),
        },
    )


@login_required
def roster_import(request, class_id):
    classroom = selectors.get_authorized_class(request.user, class_id)
    if not can_manage_class(request.user, classroom):
        raise Http404
    preview, errors, committed = None, [], False
    if request.method == "POST":
        form = RosterImportForm(request.POST, request.FILES)
        if form.is_valid():
            content = form.cleaned_data["csv_file"]
            try:
                plan = active_class_plan(classroom)
                teams = (
                    list(Team.objects.filter(plan=plan).values_list("name", flat=True))
                    if plan is not None
                    else None
                )
                result = parse_roster_csv(content, known_teams=teams)
                preview = result["rows"]
                errors = result["errors"]
                if plan is None and any(row["group"] for row in preview):
                    errors.insert(0, {"line": 0, "problem": "请先在长期小组里新建方案"})
                if form.cleaned_data["confirm"] and not errors:
                    commit_roster(classroom, preview)
                    committed = True
                    preview = None
            except RosterFormatError as e:
                errors = [{"line": 0, "problem": str(e)}]
        else:
            errors = [{"line": 0, "problem": "请选择 UTF-8 编码的 CSV 文件"}]
    return render(
        request,
        "console/roster_import.html",
        {"classroom": classroom, "preview": preview, "errors": errors, "committed": committed},
    )


@login_required
def notices_list(request, class_id):
    classroom = selectors.get_authorized_class(request.user, class_id)
    return render(
        request,
        "console/notices.html",
        {"classroom": classroom, "rows": selectors.class_notices(classroom)},
    )


@login_required
def notice_detail(request, class_id, code):
    classroom = selectors.get_authorized_class(request.user, class_id)
    notice = selectors.notice_or_404(classroom, code)
    data = selectors.notice_detail_data(notice)
    return render(
        request,
        "console/notice_detail.html",
        {
            "classroom": classroom,
            "notice": notice,
            "revisions": data["revisions"],
            "assignments": data["assignments"],
            "counts": data["counts"],
            "new_member_count": class_actions.missing_recipients(notice).count() if can_manage_class(request.user, classroom) else 0,
            "can_manage": can_manage_class(request.user, classroom),
            "can_remind": can_remind(request.user, classroom),
        },
    )


@login_required
@require_POST
def notice_action(request, class_id, code):
    classroom = selectors.get_authorized_class(request.user, class_id)
    action_name = request.POST.get("action", "")
    if action_name == "remind":
        if not can_remind(request.user, classroom):
            raise Http404
    elif action_name:
        if not can_manage_class(request.user, classroom):
            raise Http404
    notice = selectors.notice_or_404(classroom, code)
    form = NoticeActionForm(request.POST)
    if not form.is_valid():
        return render(request, "console/error.html", {"message": "表单字段不合法"}, status=422)
    data = form.cleaned_data
    action = data["action"]
    actor = request.user.username

    if action == "add_recipients":
        class_actions.send_to_new_members(notice, actor)
        return redirect("console-notice-detail", class_id=classroom.id, code=notice.short_code)

    if action == "revise":
        changes = {}
        if data.get("due_at"):
            changes["due_at"] = data["due_at"]
        if data.get("title"):
            changes["title"] = data["title"]
        if not changes:
            return render(request, "console/error.html", {"message": "未提供任何变更字段"}, status=422)
        changes["reason"] = "班委网站修订"
        try:
            revise_notice(
                notice_id=notice.id,
                actor=actor,
                actor_user=request.user,
                changes=changes,
                expected_revision=data.get("expected_revision"),
                remind_before_minutes=data.get("remind_before_minutes"),
            )
        except ReviseError as e:
            return render(request, "console/error.html", {"message": e.message}, status=e.status)
        return redirect("console-notice-detail", class_id=classroom.id, code=notice.short_code)

    if action == "cancel":
        if not class_actions.cancel_notice(notice, actor=actor, actor_user=request.user):
            return render(request, "console/error.html", {"message": "通知已取消或已归档"}, status=409)
        return redirect("console-notice-detail", class_id=classroom.id, code=notice.short_code)

    if action == "remind":
        if notice.status != notice.STATUS_ACTIVE:
            return render(request, "console/error.html", {"message": "通知已取消或归档，无法催办"}, status=409)
        try:
            remind_notice(notice, actor=actor, actor_user=request.user)
        except RemindError as e:
            return render(request, "console/error.html", {"message": e.message}, status=e.status)
        return redirect("console-notice-detail", class_id=classroom.id, code=notice.short_code)

    if action == "close":
        class_actions.close_notice(notice, actor=actor)
        return redirect("console-notice-detail", class_id=classroom.id, code=notice.short_code)
    raise Http404


@login_required
@require_POST
def manual_mark(request, class_id, code):
    classroom = selectors.get_authorized_class(request.user, class_id)
    if not can_manage_class(request.user, classroom):
        raise Http404
    notice = selectors.notice_or_404(classroom, code)
    form = ManualMarkForm(request.POST)
    if not form.is_valid():
        return render(request, "console/error.html", {"message": "表单字段不合法"}, status=422)
    if not class_actions.mark_assignment(notice, form.cleaned_data["assignment_id"],
                                         form.cleaned_data["mark"], request.user.username):
        raise Http404
    return redirect("console-notice-detail", class_id=classroom.id, code=notice.short_code)


def csrf_failure(request, reason=""):
    return HttpResponse("会话已过期或令牌无效，请重新登录后重试。", status=401)
