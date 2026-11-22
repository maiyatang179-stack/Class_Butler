"""修订事务：expected_revision 乐观锁、版本递增、终止旧提醒、创建新版提醒与变更说明。"""

from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from apps.delivery.models import Issue, OutboundJob
from apps.notices.models import Notice, NoticeRevision
from apps.notices.services import render_change_text
from apps.roster.models import AuditEvent, ContactBinding


class ReviseError(Exception):
    def __init__(self, code: str, message: str, status: int = 409):
        self.code = code
        self.message = message
        self.status = status
        super().__init__(message)


def _contact_key_for(bot, student):
    binding = ContactBinding.objects.filter(
        bot=bot, student=student, status=ContactBinding.STATUS_VERIFIED
    ).first()
    return binding.contact_key if binding else None


def revise_notice(
    *,
    notice_id,
    bot,
    actor: str,
    changes: dict,
    expected_revision: int | None = None,
    remind_before_minutes: int | None = None,
    room_key: str = "",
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
            group_plan=latest.group_plan,
        )
        notice.current_revision = new_revision_no
        notice.save(update_fields=["current_revision", "updated_at"])

        OutboundJob.objects.filter(
            notice=notice, kind=OutboundJob.KIND_REMINDER, revision=old_revision,
            state=OutboundJob.STATE_QUEUED,
        ).update(state=OutboundJob.STATE_SKIPPED, last_error="旧版本提醒已终止")

        now = timezone.now()
        active_assignments = notice.assignment_set.filter(revoked_at__isnull=True).select_related("student")
        change_text = render_change_text(
            notice.classroom.name, notice.short_code, new_title, new_due, notice.classroom.timezone
        )
        for assignment in active_assignments:
            if bot is None or assignment.done_at is not None:
                continue
            contact_key = _contact_key_for(bot, assignment.student)
            if not contact_key:
                Issue.objects.create(
                    kind=Issue.KIND_NO_FRIEND,
                    bot=bot,
                    classroom_id=notice.classroom_id,
                    notice_code=notice.short_code,
                    detail=f"学生 {assignment.student.name} 尚未绑定有效好友，变更说明进入补联清单",
                )
                continue
            OutboundJob.objects.create(
                bot=bot, notice=notice, assignment=assignment, revision=new_revision_no,
                kind=OutboundJob.KIND_CHANGE,
                dedupe_key=f"change/{assignment.id}/{new_revision_no}",
                target_type="direct", target_key=contact_key, text=change_text, run_at=now,
            )
            if new_remind_at:
                OutboundJob.objects.create(
                    bot=bot, notice=notice, assignment=assignment, revision=new_revision_no,
                    kind=OutboundJob.KIND_REMINDER,
                    dedupe_key=f"reminder/{assignment.id}/{new_revision_no}/1",
                    target_type="direct", target_key=contact_key,
                    text=change_text, run_at=new_remind_at,
                )
        if room_key:
            OutboundJob.objects.create(
                bot=bot, notice=notice, revision=new_revision_no,
                kind=OutboundJob.KIND_ACK,
                dedupe_key=f"ack/{notice.id}/{new_revision_no}",
                target_type="group", target_key=room_key, text=change_text, run_at=now,
            )

        AuditEvent.objects.create(
            actor=actor,
            classroom=notice.classroom,
            action="notice.revise",
            object_ref=notice.short_code,
            summary=f"修订至版本 {new_revision_no}：" + "、".join(changes.keys()),
        )
    return notice
