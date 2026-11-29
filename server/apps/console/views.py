"""班委网站视图：登录会话 + CSRF；每个读写操作均从授权班级范围查询，越权 404。"""


from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.db.models import Count, Q
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import urlencode
from django.views.decorators.http import require_POST

from apps.console import selectors
from apps.console.campus import home
from apps.console.class_admin import class_parent_url
from apps.console.forms import ManualMarkForm, NoticeActionForm, RosterImportForm
from apps.console.models import PushDevice
from apps.console.navigation import (
    chat_anchor_url,
    classes_home,
    classes_home_label,
    from_value,
)
from apps.roster.csv_import import RosterFormatError, commit_roster, parse_roster_csv
from apps.roster.models import Membership, Team
from apps.roster.permissions import can_manage_class, can_remind, is_admin
from apps.roster.selectors import active_class_plan, team_of
from apps.workflows import class_actions
from apps.workflows.followups import RemindError, remind_notice
from apps.workflows.notice_templates import time_label
from apps.workflows.revise_notice import ReviseError, revise_notice

_NOTICES_LIST_FROM = ("chat", "classes")


def _list_from(request) -> str:
    """通知列表自己的来源（还原给详情页返回时用）。"""
    value = request.GET.get("list_from", "")
    return value if value in _NOTICES_LIST_FROM else ""


def _detail_back(request, classroom, notice):
    """通知详情页的返回箭头：按来源决定去向，返回 (back_url, back_label, keep_query)。

    keep_query 是操作表单与重定向要保留的查询串（仅白名单值，安全拼接）。
    """
    value = from_value(request)
    list_from = _list_from(request)
    notices_url = reverse("console-notices", args=[classroom.pk])
    if value == "chat":
        message = getattr(notice, "chatmessage", None)
        back_url = chat_anchor_url(classroom, message.pk) if message else (
            reverse("class-chat", args=[classroom.pk]))
        back_label = "返回群聊"
    elif value == "tasks":
        back_url, back_label = reverse("my-tasks"), "返回待办"
    elif value == "assistant":
        back_url, back_label = reverse("assistant-chat"), "返回助手"
    elif value == "notices":
        back_url = notices_url + f"?from={list_from}" if list_from else notices_url
        back_label = "返回群通知"
    else:
        back_url, back_label = notices_url, "返回群通知"
    query = {}
    if value:
        query["from"] = value
    if list_from:
        query["list_from"] = list_from
    return back_url, back_label, urlencode(query) if query else ""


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
    # 第 19 批：管理员看“院系 → 班级”两级，老师、学委仍看自己的班级卡片
    if is_admin(request.user):
        from apps.console.class_admin import departments_home

        return departments_home(request)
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
            "without_account": sum(1 for m in memberships if m.student.web_user_id is None),
            "created": request.GET.get("created") == "1",
            "is_admin": is_admin(request.user),
            "back_url": class_parent_url(request.user, classroom) if is_admin(request.user) else classes_home(request.user),
            "back_label": "返回院系" if is_admin(request.user) else classes_home_label(request.user),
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
        {"classroom": classroom, "preview": preview, "errors": errors, "committed": committed,
         "back_url": reverse("console-roster", args=[classroom.pk]),
         "back_label": "返回名册"},
    )


@login_required
def notices_list(request, class_id):
    classroom = selectors.get_authorized_class(request.user, class_id)
    from apps.console.navigation import back_context

    back_url, back_label, _ = back_context(
        request, classroom,
        (classes_home(request.user), classes_home_label(request.user)),
        _NOTICES_LIST_FROM,
    )
    return render(
        request,
        "console/notices.html",
        {"classroom": classroom, "rows": selectors.class_notices(classroom),
         "back_url": back_url, "back_label": back_label,
         "list_from": from_value(request, _NOTICES_LIST_FROM)},
    )


@login_required
def notice_detail(request, class_id, code):
    classroom = selectors.get_authorized_class(request.user, class_id)
    notice = selectors.notice_or_404(classroom, code)
    data = selectors.notice_detail_data(notice)
    back_url, back_label, keep_query = _detail_back(request, classroom, notice)
    return render(
        request,
        "console/notice_detail.html",
        {
            "classroom": classroom,
            "notice": notice,
            "revisions": data["revisions"],
            "assignments": data["assignments"],
            "counts": data["counts"],
            "current": data["current"],
            "current_time_label": time_label(notice.template),
            "new_member_count": class_actions.missing_recipients(notice).count() if can_manage_class(request.user, classroom) else 0,
            "can_manage": can_manage_class(request.user, classroom),
            "can_remind": can_remind(request.user, classroom),
            "back_url": back_url,
            "back_label": back_label,
            "keep_query": keep_query,
        },
    )


def _redirect_detail(request, classroom, notice):
    """操作后重定向回详情页，保留 from / list_from 来源参数。"""
    url = reverse("console-notice-detail", kwargs={"class_id": classroom.id, "code": notice.short_code})
    _, _, keep_query = _detail_back(request, classroom, notice)
    if keep_query:
        url += "?" + keep_query
    return redirect(url)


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
        return _redirect_detail(request, classroom, notice)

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
        return _redirect_detail(request, classroom, notice)

    if action == "cancel":
        if not class_actions.cancel_notice(notice, actor=actor, actor_user=request.user):
            return render(request, "console/error.html", {"message": "通知已取消或已归档"}, status=409)
        return _redirect_detail(request, classroom, notice)

    if action == "remind":
        if notice.status != notice.STATUS_ACTIVE:
            return render(request, "console/error.html", {"message": "通知已取消或归档，无法催办"}, status=409)
        try:
            remind_notice(notice, actor=actor, actor_user=request.user)
        except RemindError as e:
            return render(request, "console/error.html", {"message": e.message}, status=e.status)
        return _redirect_detail(request, classroom, notice)

    if action == "close":
        class_actions.close_notice(notice, actor=actor)
        return _redirect_detail(request, classroom, notice)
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
    return _redirect_detail(request, classroom, notice)


def csrf_failure(request, reason=""):
    return HttpResponse("会话已过期或令牌无效，请重新登录后重试。", status=401)
