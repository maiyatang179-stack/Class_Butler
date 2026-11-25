"""网站助手的后台处理：发布后的跟进摘要。

第 5A 批起发布入口移至助手对话窗口（assistant_flow），本模块只保留
对已发布通知的群聊跟进摘要。
"""
from django.utils import timezone

from apps.chat.models import ChatMessage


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
        if message.assistant_reply != summary:
            ChatMessage.objects.filter(pk=message.pk).update(assistant_reply=summary)
