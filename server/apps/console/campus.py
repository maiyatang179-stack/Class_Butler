"""网站班级会话、通知预览与学生收件箱。"""
import uuid
from datetime import timedelta

from django import forms
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, F, OuterRef, Q, Subquery
from django.db.models.functions import Coalesce
from django.http import Http404, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.console.models import ChatMessage
from apps.roster.models import Classroom, Membership
from apps.roster.permissions import managed_class_ids
from apps.roster.selectors import get_authorized_class
from apps.workflows.publish_notice import PublishError, PublishItem, publish_notice
from apps.workflows.web_notices import current_revisions, personal, preview, with_revision


def home(user):
    return redirect("console-overview" if managed_class_ids(user) else "my-tasks")


def visible_rooms(user):
    joined = Membership.objects.filter(student__web_user=user, active=True).values("classroom_id")
    return Classroom.objects.filter(Q(id__in=managed_class_ids(user)) | Q(id__in=joined)).order_by("name", "pk")


@login_required
def tasks(request):
    rows = with_revision(personal(request.user)).select_related("classroom", "notice", "notice__chatmessage")
    completed = request.GET.get("view") == "done"
    if completed:
        rows = rows.filter(done_at__isnull=False).order_by("-done_at")
    else:
        rows = rows.filter(done_at__isnull=True, notice__status="active").order_by("due", "pk")
    if request.GET.get("fragment") == "1":
        return render(request, "console/task_list.html",
                      {"rows": rows, "completed": completed, "now": timezone.now()})
    manage_rows = _manage_pending(request.user)
    return render(request, "console/tasks.html", {"rows": rows, "completed": completed, "now": timezone.now(),
        "push_key": settings.WEB_PUSH_PUBLIC_KEY, "task_view": True, "classes": conversations(request.user),
        "manage_rows": manage_rows})


def _manage_pending(user):
    """老师/学委待办：管理班级里已过截止时间且仍有人未完成的通知。"""
    ids = managed_class_ids(user)
    if not ids:
        return []
    from apps.notices.models import Notice, NoticeRevision
    now = timezone.now()
    pending_count = Count("assignment", filter=Q(
        assignment__done_at__isnull=True, assignment__revoked_at__isnull=True))
    notices = (Notice.objects.filter(classroom_id__in=ids, status=Notice.STATUS_ACTIVE)
               .annotate(due=Subquery(NoticeRevision.objects.filter(
                   notice=OuterRef("pk"), revision=OuterRef("current_revision")).values("due_at")[:1]),
                   title_text=Subquery(NoticeRevision.objects.filter(
                       notice=OuterRef("pk"), revision=OuterRef("current_revision")).values("title")[:1]),
                   pending=pending_count)
               .filter(due__lt=now, pending__gt=0)
               .select_related("classroom").order_by("due")[:50])
    return [{"classroom": n.classroom, "classroom_id": n.classroom_id,
             "notice": n, "title": n.title_text, "pending": n.pending} for n in notices]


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
    return redirect("my-tasks")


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
    memberships = Membership.objects.filter(
        student__web_user=request.user, active=True
    ).select_related("classroom").order_by("classroom__name")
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
        command = text.startswith("@班务助手") and manager
        message, created = ChatMessage.objects.get_or_create(author=request.user, request_id=key,
            defaults={"classroom": room, "text": text, "is_request": command, "draft": {"auto": True} if command and request.POST.get("assistant_mode") == "auto" else {}})
        if message.classroom_id != class_id or message.text != text:
            return HttpResponseBadRequest("请求标识已使用")
        if message.is_request and manager and not message.notice_id and request.POST.get("assistant_mode") != "auto":
            if created:
                message.draft = preview(text.removeprefix("@班务助手").strip(), room, message.created_at)
                message.save(update_fields=["draft"])
            return redirect("chat-confirm", class_id=room.pk, pk=message.pk)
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
    context = {"classroom": room, "feed": feed, "manager": manager, "page": page, "request_id": uuid.uuid4()}
    template = "console/feed.html" if request.GET.get("fragment") == "1" else "console/chat.html"
    if template == "console/chat.html":
        context["classes"] = conversations(request.user)
    return render(request, template, context)


class PublicationForm(forms.Form):
    title = forms.CharField(label="事项", max_length=255)
    audience_type = forms.ChoiceField(label="接收范围", choices=[("class", "全班"), ("group", "小组")])
    audience_label = forms.CharField(label="小组名称", max_length=64, required=False)
    due_at = forms.DateTimeField(label="截止时间", widget=forms.DateTimeInput(attrs={"type": "datetime-local"}))
    remind_before_minutes = forms.IntegerField(label="提前提醒（分钟）", min_value=0, max_value=1440, required=False)

    def clean(self):
        data = super().clean()
        due = data.get("due_at")
        if due and due <= timezone.now():
            self.add_error("due_at", "截止时间须晚于当前时间")
        if due and due - timedelta(minutes=data.get("remind_before_minutes") or 0) < timezone.now():
            self.add_error("remind_before_minutes", "提醒时间须晚于当前时间")
        return data


@login_required
def confirm(request, class_id, pk):
    room = get_authorized_class(request.user, class_id)
    messages = ChatMessage.objects.filter(classroom=room, author=request.user, is_request=True)
    message = get_object_or_404(messages, pk=pk)
    if message.notice_id:
        return redirect("class-chat", class_id=class_id)
    form = PublicationForm(request.POST if request.method == "POST" else None, initial=message.draft)
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                message = messages.select_for_update().get(pk=pk)
                if not message.notice_id:
                    message.notice = publish_notice(classroom=room, author=request.user,
                        item=PublishItem(**form.cleaned_data, evidence=message.text))
                    message.save(update_fields=["notice"])
            return redirect("class-chat", class_id=class_id)
        except PublishError as exc:
            form.add_error(None, exc.message)
    return render(request, "console/confirm.html", {"classroom": room, "message": message, "form": form})


@login_required
@require_POST
def retry_request(request, class_id, pk):
    get_authorized_class(request.user, class_id)
    message = get_object_or_404(ChatMessage, pk=pk, classroom_id=class_id, author=request.user, is_request=True)
    ChatMessage.objects.filter(pk=message.pk, notice__isnull=True, processing_until__isnull=True).update(draft={"auto": True})
    return redirect("class-chat", class_id=class_id)
