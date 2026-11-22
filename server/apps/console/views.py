"""班委网站视图：登录会话 + CSRF；每个读写操作均从授权班级范围查询，越权 404。"""


from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from apps.console import selectors
from apps.console.forms import ManualMarkForm, NoticeActionForm, RosterImportForm
from apps.roster import services as roster_services
from apps.roster.models import BotAccount, ClassRole, Membership, RoomBinding
from apps.workflows import class_actions


def _is_owner(user, classroom) -> bool:
    if user.is_superuser:
        return True
    return ClassRole.objects.filter(
        classroom=classroom, web_user=user, role=ClassRole.ROLE_OWNER
    ).exists()


def _can_publish(user, classroom) -> bool:
    if user.is_superuser:
        return True
    return ClassRole.objects.filter(classroom=classroom, web_user=user).exists()


def login_view(request):
    from apps.console.campus import home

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
    from apps.console.models import PushDevice

    PushDevice.objects.filter(user=request.user, pk=request.session.get("push_device")).delete()
    logout(request)
    return redirect("console-login")


@login_required
def overview(request):
    classes = selectors.list_authorized_classes(request.user)
    from django.db.models import Count, Q

    classes = classes.annotate(open_tasks=Count("assignment", filter=Q(
        assignment__done_at__isnull=True, assignment__revoked_at__isnull=True, assignment__notice__status="active"
    )))
    return render(request, "console/overview.html", {"classes": classes})


@login_required
def roster_page(request, class_id):
    classroom = selectors.get_authorized_class(request.user, class_id)
    memberships = list(
        Membership.objects.filter(classroom=classroom, active=True).select_related("student__web_user").order_by("student__student_no")
    )
    return render(
        request,
        "console/roster.html",
        {
            "classroom": classroom,
            "memberships": memberships,
            "is_owner": _is_owner(request.user, classroom),
        },
    )


@login_required
def roster_import(request, class_id):
    classroom = selectors.get_authorized_class(request.user, class_id)
    if not _is_owner(request.user, classroom):
        raise Http404
    from apps.roster.csv_import import RosterFormatError, commit_roster, parse_roster_csv

    preview, errors, committed = None, [], False
    if request.method == "POST":
        form = RosterImportForm(request.POST, request.FILES)
        if form.is_valid():
            content = form.cleaned_data["csv_file"]
            try:
                groups = list(
                    Membership.objects.filter(classroom=classroom, active=True)
                    .exclude(group_key="")
                    .values_list("group_key", flat=True)
                    .distinct()
                )
                result = parse_roster_csv(content, known_groups=groups)
                preview = result["rows"]
                errors = result["errors"]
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
@require_POST
def room_bind(request, class_id):
    classroom = selectors.get_authorized_class(request.user, class_id)
    if not _is_owner(request.user, classroom):
        raise Http404
    bot_key = request.POST.get("bot_key", "")
    room_key = request.POST.get("room_key", "")
    room_name = request.POST.get("room_name", "")
    bind_code = request.POST.get("bind_code", "") or None
    bot = BotAccount.objects.filter(bot_key=bot_key).first()
    if bot is None or not room_key:
        return render(request, "console/error.html", {"message": "bot 或群标识缺失"}, status=422)
    try:
        roster_services.bind_room(bot, room_key, room_name, classroom, actor=request.user.username, bind_code=bind_code)
    except roster_services.BindCodeError as e:
        return render(request, "console/error.html", {"message": e.message}, status=422)
    return redirect("console-roster", class_id=classroom.id)


@login_required
@require_POST
def room_unbind(request, class_id, binding_id):
    classroom = selectors.get_authorized_class(request.user, class_id)
    if not _is_owner(request.user, classroom):
        raise Http404
    binding = RoomBinding.objects.filter(pk=binding_id, classroom=classroom, active=True).first()
    if binding is None:
        raise Http404
    roster_services.unbind_room(binding, actor=request.user.username)
    return redirect("console-roster", class_id=classroom.id)


@login_required
@require_POST
def contact_verify(request, class_id):
    classroom = selectors.get_authorized_class(request.user, class_id)
    if not _is_owner(request.user, classroom):
        raise Http404
    bot = BotAccount.objects.filter(bot_key=request.POST.get("bot_key", "")).first()
    contact_key = request.POST.get("contact_key", "")
    student = Membership.objects.filter(
        classroom=classroom, student__student_no=request.POST.get("student_no", ""), active=True
    ).select_related("student").first()
    if bot is None or not contact_key or student is None:
        return render(request, "console/error.html", {"message": "参数缺失或学生不在本班"}, status=422)
    try:
        roster_services.confirm_contact_binding(bot, contact_key, student.student, verified_by=request.user.username)
    except ValueError as e:
        return render(request, "console/error.html", {"message": str(e)}, status=422)
    return redirect("console-roster", class_id=classroom.id)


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
            "can_publish": _can_publish(request.user, classroom),
        },
    )


@login_required
@require_POST
def notice_action(request, class_id, code):
    classroom = selectors.get_authorized_class(request.user, class_id)
    if not _can_publish(request.user, classroom):
        raise Http404
    notice = selectors.notice_or_404(classroom, code)
    form = NoticeActionForm(request.POST)
    if not form.is_valid():
        return render(request, "console/error.html", {"message": "表单字段不合法"}, status=422)
    data = form.cleaned_data
    action = data["action"]
    actor = request.user.username

    if action == "publish":
        if notice.status != notice.STATUS_DRAFT:
            return render(request, "console/error.html", {"message": "仅草稿可发布"}, status=409)
        return _publish_draft(request, classroom, notice, data, actor)

    if action == "revise":
        from apps.workflows.revise_notice import ReviseError, revise_notice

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
                bot=None,
                actor=actor,
                changes=changes,
                expected_revision=data.get("expected_revision"),
                remind_before_minutes=data.get("remind_before_minutes"),
            )
        except ReviseError as e:
            return render(request, "console/error.html", {"message": e.message}, status=e.status)
        return redirect("console-notice-detail", class_id=classroom.id, code=notice.short_code)

    if action == "cancel":
        class_actions.cancel_notice(notice, actor=actor)
        return redirect("console-notice-detail", class_id=classroom.id, code=notice.short_code)

    if action == "remind":
        return _remind(request, classroom, notice, data, actor)

    if action == "close":
        class_actions.close_notice(notice, actor=actor)
        return redirect("console-notice-detail", class_id=classroom.id, code=notice.short_code)
    raise Http404


def _first_bot(classroom):
    binding = RoomBinding.objects.filter(classroom=classroom, active=True).select_related("bot").first()
    return binding.bot if binding else None


def _publish_draft(request, classroom, notice, data, actor):
    from apps.workflows.publish_notice import PublishError, PublishItem, publish_notice

    if not data.get("title") or not data.get("due_at") or not data.get("audience_type"):
        return render(request, "console/error.html", {"message": "发布需要标题、对象和截止时间"}, status=422)
    item = PublishItem(
        title=data["title"],
        audience_type=data["audience_type"],
        audience_label=data.get("audience_label") or "",
        due_at=data["due_at"],
        remind_before_minutes=data.get("remind_before_minutes"),
        evidence="班委网站手工补全",
    )
    bot = None
    try:
        published = publish_notice(
            classroom_id=classroom.id,
            bot=bot,
            sender_key=actor,
            source_event=notice.source_event,
            item=item,
            web_user=request.user,
        )
    except PublishError as e:
        return render(request, "console/error.html", {"message": e.message}, status=422)
    notice.delete()
    return redirect("console-notice-detail", class_id=classroom.id, code=published.short_code)


def _remind(request, classroom, notice, data, actor):
    """定向催办：提交后服务器按最新进度重算实际名单；operation_key 幂等吸收重复点击。"""
    from django.utils import timezone

    notice.assignment_set.filter(notice__status="active", done_at__isnull=True, revoked_at__isnull=True).update(nudged_at=timezone.now())
    return redirect("console-notice-detail", class_id=classroom.id, code=notice.short_code)


@login_required
@require_POST
def manual_mark(request, class_id, code):
    classroom = selectors.get_authorized_class(request.user, class_id)
    if not _can_publish(request.user, classroom):
        raise Http404
    notice = selectors.notice_or_404(classroom, code)
    form = ManualMarkForm(request.POST)
    if not form.is_valid():
        return render(request, "console/error.html", {"message": "表单字段不合法"}, status=422)
    if not class_actions.mark_assignment(notice, form.cleaned_data["assignment_id"],
                                         form.cleaned_data["mark"], request.user.username):
        raise Http404
    return redirect("console-notice-detail", class_id=classroom.id, code=notice.short_code)


@login_required
def exceptions_page(request, class_id):
    classroom = selectors.get_authorized_class(request.user, class_id)
    issues = selectors.class_issues(classroom)
    return render(
        request,
        "console/exceptions.html",
        {"classroom": classroom, "issues": issues, "is_owner": _is_owner(request.user, classroom)},
    )


@login_required
@require_POST
def issue_resolve(request, class_id, issue_id):
    classroom = selectors.get_authorized_class(request.user, class_id)
    if not _is_owner(request.user, classroom):
        raise Http404
    if not class_actions.resolve_class_issue(classroom, issue_id, request.POST.get("resolution", "人工补联"),
                                            request.user.username, request.POST.get("resend") == "1"):
        raise Http404
    return redirect("console-exceptions", class_id=classroom.id)

def csrf_failure(request, reason=""):
    return HttpResponse("会话已过期或令牌无效，请重新登录后重试。", status=401)
