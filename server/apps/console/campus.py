"""网站班级会话、通知预览与学生收件箱。"""
import re
import uuid

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import F, OuterRef, Q, Subquery
from django.db.models.functions import Coalesce
from django.http import Http404, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from apps.chat.models import ChatMessage, DirectMessage
from apps.roster.models import Classroom, Membership
from apps.roster.permissions import managed_class_ids, manages_any_class
from apps.roster.selectors import active_class_plan, team_of
from apps.roster.teams import join_temp_team, random_fill
from apps.workflows.class_dashboard import (
    assignment_team_infos,
    overdue_notices_for,
    task_team_context,
    team_deadline_notices_for,
    team_fill_target_or_404,
)
from apps.workflows.direct_messages import publish_by_text
from apps.workflows.notice_templates import done_label, done_state, time_label
from apps.workflows.web_notices import (
    ack_teacher_notice,
    current_revisions,
    on_behalf_notices,
    personal,
    with_revision,
)

_DM_PREFIX_RE = re.compile(r"^【[^【】｜]+｜[^【】｜]+】")


def home(user):
    """登录后的首页：能管理班级的人进入助手对话窗口，学生进待办。"""
    return redirect("assistant-chat" if manages_any_class(user) else "my-tasks")


def visible_rooms(user):
    joined = Membership.objects.filter(student__web_user=user, active=True).values("classroom_id")
    return Classroom.objects.filter(Q(id__in=managed_class_ids(user)) | Q(id__in=joined)).order_by("name", "pk")


def _tasks_version(rows) -> str:
    """列表版本号：任务条数+本批任务最新的回执/催办/通知更新时间。

    条数参与版本号：取消一条通知后任务从列表消失，即使剩余任务的最大
    时间戳不变，版本号也会变化，客户端局部刷新才能移除该卡片。
    """
    latest = None
    for a in rows:
        for ts in (a.ack_at, a.done_at, a.nudged_at, a.notice.updated_at):
            if ts and (latest is None or ts > latest):
                latest = ts
    return f"{len(rows)}|{latest.isoformat() if latest else 'empty'}"


@login_required
def tasks(request):
    rows = with_revision(personal(request.user)).select_related(
        "classroom", "notice", "notice__chatmessage", "notice__team_plan"
    )
    completed = request.GET.get("view") == "done"
    if completed:
        rows = rows.filter(done_at__isnull=False).order_by("-done_at")
    else:
        rows = rows.filter(done_at__isnull=True, notice__status="active").order_by("due", "pk")
    if request.GET.get("fragment") == "1":
        row_list = list(rows)
        team_infos = assignment_team_infos(row_list)
        for row in row_list:
            row.time_label = time_label(row.notice.template)
            row.done_label = done_label(row.notice.template)
            row.done_state = done_state(row.notice.template)
            row.team_info = team_infos.get(row.pk)
        return render(request, "console/task_list.html",
                      {"rows": row_list, "completed": completed, "now": timezone.now(),
                       "data_version": _tasks_version(row_list)})
    manage_rows = overdue_notices_for(request.user)
    team_rows = team_deadline_notices_for(request.user)
    on_behalf_rows = _on_behalf_rows(request.user)
    has_membership = Membership.objects.filter(
        student__web_user=request.user, active=True).exists()
    is_manager = bool(managed_class_ids(request.user))
    row_list = list(rows)
    team_infos = assignment_team_infos(row_list)
    for row in row_list:
        row.time_label = time_label(row.notice.template)
        row.done_label = done_label(row.notice.template)
        row.done_state = done_state(row.notice.template)
        row.team_info = team_infos.get(row.pk)
    return render(request, "console/tasks.html", {"rows": row_list, "completed": completed, "now": timezone.now(),
        "push_key": settings.WEB_PUSH_PUBLIC_KEY if has_membership else "",
        "task_view": True, "classes": conversations(request.user),
        "manage_rows": manage_rows, "has_membership": has_membership, "is_manager": is_manager,
        "on_behalf_rows": on_behalf_rows, "team_rows": team_rows,
        "data_version": _tasks_version(rows)})


def _on_behalf_rows(user):
    """学委代发的未知晓提醒：查询逻辑在 workflows 层（5B REQ-A-05）。"""
    return on_behalf_notices(user)


@login_required
@require_POST
def teacher_ack(request, pk):
    """被代发老师点“知道了”：写 teacher_seen_at，卡片消失。"""
    if not ack_teacher_notice(request.user, pk):
        raise Http404
    return redirect("my-tasks")


@login_required
@require_POST
def receipt(request, pk):
    action = request.POST.get("action")
    if action not in ("ack", "done"):
        return HttpResponseBadRequest("请选择确认或完成")
    rows = personal(request.user).filter(pk=pk, notice__status="active")
    now = timezone.now()
    changes = {"ack_at": Coalesce(F("ack_at"), now)}
    if action == "done":
        changes["done_at"] = Coalesce(F("done_at"), now)
    if not rows.update(**changes):
        raise Http404
    next_url = request.POST.get("next", "")
    if next_url and url_has_allowed_host_and_scheme(
        next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return redirect(next_url)
    return redirect("my-tasks")


@login_required
def task_team(request, pk):
    """6B REQ-F-02 + 第 12 批：学生查看/选择/更换临时组队小组；仅本人可访问。"""
    assignment = personal(request.user).filter(pk=pk).select_related(
        "notice", "notice__team_plan", "classroom"
    ).first()
    if assignment is None:
        raise Http404
    context = task_team_context(assignment)
    if context is None:
        raise Http404
    plan = context["plan"]
    if context["closed"]:
        return render(request, "console/task_team_closed.html",
                      {"assignment": assignment, **context})
    if not context["can_join"]:
        raise Http404
    error = ""
    message = ""
    if request.method == "POST":
        try:
            join_temp_team(request.user, plan, request.POST.get("team_name", ""))
        except ValueError as exc:
            error = str(exc)
        else:
            message = request.POST.get("team_name", "")
    if request.method == "POST" or message:
        context = task_team_context(assignment)
        context["message"] = message
    return render(request, "console/task_team.html",
                  {"assignment": assignment, "error": error, **context})


@login_required
@require_POST
def team_fill(request, notice_id):
    """6B REQ-F-04：老师/学委/管理员对组队已截止的通知随机补齐。"""
    notice = team_fill_target_or_404(request.user, notice_id)
    random_fill(notice.team_plan)
    return redirect("my-tasks")


@login_required
def assistant_inbox(request):
    """班务助手私聊页：只显示当前用户的私聊，打开即全部标为已读。

    卡片第一行已显示班级与编号，正文去掉开头的“【班级｜编号】”前缀。
    每页 30 条，最新的在最下面；分页做法与群聊一致（倒序取页再反转），
    但把已读标记保持为全量更新，不随页码缩小范围。
    """
    if not Membership.objects.filter(student__web_user=request.user, active=True).exists():
        raise Http404
    now = timezone.now()
    DirectMessage.objects.filter(recipient=request.user, read_at__isnull=True).update(read_at=now)
    messages = (
        DirectMessage.objects.filter(recipient=request.user)
        .select_related("classroom", "notice", "assignment", "assignment__notice")
        .order_by("-created_at")
    )
    page = Paginator(messages, 30).get_page(request.GET.get("page", 1))
    feed = list(reversed(page.object_list))
    for message in feed:
        if message.notice_id:
            message.done_state = done_state(message.notice.template)
            if message.assignment_id:
                message.assignment.done_label = done_label(message.notice.template)
        message.plain_text = _DM_PREFIX_RE.sub("", message.text, count=1)
    # 第 15 批：新通知私信下方折叠显示长通知原文
    revisions = current_revisions([m.notice_id for m in feed if m.notice_id and m.kind == "new"])
    for message in feed:
        revision = revisions.get(message.notice_id) if message.kind == "new" else None
        message.body_details = revision.details if revision is not None else {}
        message.body = message.body_details.get("body", "")
    return render(request, "console/assistant_inbox.html", {"feed": feed, "page": page})


def conversations(user):
    latest = ChatMessage.objects.filter(classroom_id=OuterRef("pk")).order_by("-id")
    return visible_rooms(user).annotate(
        latest_text=Subquery(latest.values("text")[:1]),
        latest_at=Subquery(latest.values("created_at")[:1]),
    ).order_by(F("latest_at").desc(nulls_last=True), "name", "pk")


@login_required
def rooms(request):
    return render(request, "console/rooms.html", {"classes": conversations(request.user)})


@login_required
def my_classes(request):
    """学生只读班级页：班级名与自己所在的长期小组。"""
    memberships = list(
        Membership.objects.filter(
            student__web_user=request.user, active=True
        ).select_related("classroom").order_by("classroom__name")
    )
    for m in memberships:
        plan = active_class_plan(m.classroom)
        team = team_of(m, plan) if plan is not None else None
        m.team_name = team.name if team is not None else ""
    return render(request, "console/my_classes.html", {"memberships": memberships})


@login_required
def chat(request, class_id):
    room = get_object_or_404(visible_rooms(request.user), pk=class_id)
    manager = class_id in managed_class_ids(request.user)
    if request.method == "POST":
        text = request.POST.get("text", "").strip()
        try:
            key = uuid.UUID(request.POST.get("request_id", ""))
        except ValueError:
            return HttpResponseBadRequest("请刷新群聊后再发送")
        if not text or len(text) > 4000:
            return HttpResponseBadRequest("消息长度应为 1 至 4000 字")
        message, created = ChatMessage.objects.get_or_create(
            author=request.user, request_id=key, defaults={"classroom": room, "text": text}
        )
        if message.classroom_id != class_id or message.text != text:
            return HttpResponseBadRequest("请求标识已使用")
        if created and manager and text.startswith("@班务助手"):
            request.session["chat_assistant_hint"] = str(room.pk)
        return redirect("class-chat", class_id=room.pk)
    messages = ChatMessage.objects.filter(classroom=room).select_related("author", "notice").order_by("-id")
    anchor = request.GET.get("at", "")
    page_num = request.GET.get("page", 1)
    if anchor.isdecimal() and len(anchor) < 19:
        page_num = messages.filter(id__gt=int(anchor)).count() // 50 + 1
    page = Paginator(messages, 50).get_page(page_num)
    feed = list(reversed(page.object_list))
    notice_ids = [m.notice_id for m in feed if m.notice_id]
    revisions = current_revisions(notice_ids)
    assigned = {a.notice_id: a for a in personal(request.user).filter(notice_id__in=notice_ids)}
    for message in feed:
        message.revision = revisions.get(message.notice_id)
        message.task = assigned.get(message.notice_id)
        if message.notice_id:
            message.done_state = done_state(message.notice.template)
            if message.task:
                message.task.done_label = done_label(message.notice.template)
            message.time_label = time_label(message.notice.template)
            message.publish_by = publish_by_text(message.notice)
    context = {
        "classroom": room, "feed": feed, "manager": manager, "page": page,
        "request_id": uuid.uuid4(),
        "assistant_hint": request.session.pop("chat_assistant_hint", None) == str(room.pk),
    }
    template = "console/feed.html" if request.GET.get("fragment") == "1" else "console/chat.html"
    if template == "console/chat.html":
        context["classes"] = conversations(request.user)
    return render(request, template, context)
