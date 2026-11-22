"""网站助手的后台处理，领取租约、发布和处理状态一并提交。"""
import logging
from datetime import timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.console.campus import PublicationForm
from apps.console.models import ChatMessage
from apps.roster.models import Classroom, GroupPlan
from apps.roster.selectors import authorized_class_ids
from apps.workflows.publish_notice import PublishItem, publish_notice
from apps.workflows.web_notices import preview


def process_requests():
    now = timezone.now()
    pending = ChatMessage.objects.filter(is_request=True, notice__isnull=True, draft__auto=True).filter(
        Q(processing_until__isnull=True) | Q(processing_until__lte=now))
    for pk in list(pending.values_list("pk", flat=True)[:5]):
        lease = timezone.now() + timedelta(minutes=10)
        if not pending.filter(pk=pk).update(processing_until=lease):
            continue
        message = ChatMessage.objects.select_related("author", "classroom").get(pk=pk)
        try:
            data = preview(message.text.removeprefix("@班务助手").strip(), message.classroom, message.created_at)
            form = PublicationForm(data)
            with transaction.atomic():
                message = ChatMessage.objects.select_for_update().get(pk=pk, processing_until=lease)
                if message.notice_id:
                    continue
                if message.classroom_id not in authorized_class_ids(message.author):
                    data = {"question": "当前账号已失去本班发布权限。"}
                elif form.is_valid():
                    Classroom.objects.select_for_update().get(pk=message.classroom_id)
                    current_plan = GroupPlan.objects.filter(classroom_id=message.classroom_id, active=True).values_list("pk", flat=True).first()
                    if form.cleaned_data["audience_type"] == "group" and current_plan != data.get("group_plan_id"):
                        raise ValueError("分组在解析期间已变更，请刷新后重试")
                    message.notice = publish_notice(classroom_id=message.classroom_id, bot=None,
                        sender_key=message.author.username, source_event=None, web_user=message.author,
                        item=PublishItem(**form.cleaned_data, evidence=message.text))
                    message.assistant_reply = "通知已发布，我会跟进收到与完成情况，并提醒未完成的同学。"
                else:
                    data["question"] = data.get("question") or "请补充或核对事项、对象、截止时间和提醒时间。"
                message.draft = data
                message.processing_until = None
                message.save(update_fields=["notice", "draft", "processing_until", "assistant_reply"])
        except Exception:
            logging.getLogger(__name__).exception("网站助手请求处理失败 message=%s", pk)
            ChatMessage.objects.filter(pk=pk, processing_until=lease).update(
                draft={"question": "通知暂未发布，请核对接收范围和截止时间后重试。"}, processing_until=None)


def update_followups():
    for message in ChatMessage.objects.filter(notice__status="active").select_related("notice"):
        assignments = message.notice.assignment_set.filter(revoked_at__isnull=True)
        total = assignments.count()
        done = assignments.filter(done_at__isnull=False).count()
        received = assignments.filter(ack_at__isnull=False).count()
        revision = message.notice.noticerevision_set.get(revision=message.notice.current_revision)
        now = timezone.now()
        summary = " ".join(message.draft.get("decisions", []))
        if summary:
            summary += "。"
        summary += f"已收到 {received}/{total}，已完成 {done}/{total}。"
        if total and done == total:
            summary += "本次通知已全部完成。"
        elif revision.due_at and revision.due_at <= now:
            summary += f"截止时间已过，仍有 {total-done} 人待完成。"
        elif revision.remind_at and revision.remind_at <= now:
            summary += f"提醒时间已到，正在跟进 {total-done} 位未完成同学。"
        elif not total:
            summary += "当前没有接收学生，请核对班级名册。"
        elif revision.remind_at:
            summary += "我会在提醒时间跟进未完成的同学。"
        else:
            summary += "当前没有设置提前提醒，请在通知详情调整。"
        ChatMessage.objects.filter(pk=message.pk).update(assistant_reply=summary)
