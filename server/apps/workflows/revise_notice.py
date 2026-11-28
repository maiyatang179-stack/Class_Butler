"""修订事务：expected_revision 乐观锁、版本递增、保留回执与收件快照、写审计。"""

import uuid
from datetime import timedelta

from django.db import transaction

from apps.chat.models import ChatMessage
from apps.notices.models import Notice, NoticeRevision
from apps.roster.models import AuditEvent
from apps.workflows.direct_messages import notify_students, render_change_text


class ReviseError(Exception):
    def __init__(self, code: str, message: str, status: int = 409):
        self.code = code
        self.message = message
        self.status = status
        super().__init__(message)


def revise_notice(
    *,
    notice_id,
    actor: str,
    actor_user,
    changes: dict,
    expected_revision: int | None = None,
    remind_before_minutes: int | None = None,
) -> Notice:
    """延期只改指定字段，保留原材料要求和已有回执；修订以行锁串行化对同一通知的操作。"""
    with transaction.atomic():
        notice = Notice.objects.select_for_update().select_related("classroom").get(pk=notice_id)
        if notice.status not in (Notice.STATUS_ACTIVE, Notice.STATUS_CLOSED):
            raise ReviseError("NOTICE_NOT_ACTIVE", "通知已取消，无法修订")
        if expected_revision is not None and notice.current_revision != expected_revision:
            raise ReviseError("REVISION_CONFLICT", "通知已被他人修改，请刷新后重试")

        old_revision = notice.current_revision
        latest = NoticeRevision.objects.get(notice=notice, revision=old_revision)
        new_revision_no = old_revision + 1

        new_due = changes.get("due_at", latest.due_at)
        new_title = changes.get("title", latest.title)
        if new_due and remind_before_minutes is not None:
            new_remind_at = new_due - timedelta(minutes=remind_before_minutes)
        elif new_due and latest.remind_at and latest.due_at:
            shift = new_due - latest.due_at
            new_remind_at = latest.remind_at + shift
        else:
            new_remind_at = latest.remind_at

        NoticeRevision.objects.create(
            notice=notice,
            revision=new_revision_no,
            title=new_title,
            source_excerpt=latest.source_excerpt,
            due_at=new_due,
            remind_at=new_remind_at,
            revision_reason=changes.get("reason", ""),
            audience_snapshot=latest.audience_snapshot,
            audience_label=latest.audience_label,
            details=latest.details,
            team_plan=latest.team_plan,
        )
        notice.current_revision = new_revision_no
        notice.save(update_fields=["current_revision", "updated_at"])

        change_text = render_change_text(notice)
        if change_text is not None:
            notify_students(notice=notice, kind="change", text=change_text)
            ChatMessage.objects.create(
                classroom=notice.classroom,
                author=actor_user,
                text=change_text,
                is_request=False,
                notice=None,
                request_id=uuid.uuid4(),
            )

        AuditEvent.objects.create(
            actor=actor,
            classroom=notice.classroom,
            action="notice.revise",
            object_ref=notice.short_code,
            summary=f"修订至版本 {new_revision_no}：" + "、".join(changes.keys()),
        )
    return notice
