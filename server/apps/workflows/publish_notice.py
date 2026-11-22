"""发布事务：锁定草稿与来源事件，验证授权与收件人，同事务写通知、快照、任务与审计。"""

from dataclasses import dataclass
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from apps.delivery.models import Issue, OutboundJob
from apps.notices.models import Assignment, Notice, NoticeRevision
from apps.notices.services import render_ack_text, render_dm_text
from apps.roster.models import AuditEvent, ClassRole, Classroom, ContactBinding, GroupPlan, Membership


class PublishError(Exception):
    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(message)


@dataclass
class PublishItem:
    title: str
    audience_type: str
    audience_label: str
    due_at: object
    remind_before_minutes: int | None
    evidence: str


def _contact_key_for(bot, student) -> str | None:
    binding = ContactBinding.objects.filter(
        bot=bot, student=student, status=ContactBinding.STATUS_VERIFIED
    ).first()
    return binding.contact_key if binding else None


def publish_notice(*, classroom_id, bot, sender_key, source_event, item: PublishItem, web_user=None) -> Notice:
    with transaction.atomic():
        classroom = Classroom.objects.select_for_update().get(pk=classroom_id)

        if web_user is not None:
            authorized = web_user.is_superuser or ClassRole.objects.filter(classroom=classroom, web_user=web_user).exists()
        else:
            authorized = bot is not None and ClassRole.objects.filter(
                classroom=classroom, bot=bot, sender_key=sender_key
            ).exists()
        if not authorized:
            raise PublishError("PUBLISH_FORBIDDEN", "发布人未在本班授权名单")

        group_plan = GroupPlan.objects.filter(classroom=classroom, active=True).first()
        memberships = Membership.objects.filter(classroom=classroom, active=True).select_related("student")
        if item.audience_type == "group":
            memberships = memberships.filter(group_key=item.audience_label)
            if not memberships.exists():
                raise PublishError("INVALID_AUDIENCE", "本班未找到该小组")
        memberships = list(memberships)

        classroom.next_seq += 1
        classroom.save(update_fields=["next_seq"])
        short_code = f"{classroom.short_prefix}-{classroom.next_seq:03d}"

        now = timezone.now()
        notice = Notice.objects.create(
            classroom=classroom,
            short_code=short_code,
            status=Notice.STATUS_ACTIVE,
            current_revision=1,
            created_by=sender_key,
            source_event=source_event,
        )
        remind_at = None
        if item.remind_before_minutes:
            remind_at = item.due_at - timedelta(minutes=item.remind_before_minutes)
        NoticeRevision.objects.create(
            notice=notice,
            revision=1,
            title=item.title,
            source_excerpt=item.evidence,
            due_at=item.due_at,
            remind_at=remind_at,
            group_plan=group_plan if item.audience_type == "group" else None,
            audience_snapshot=[
                {"student_id": str(m.student_id), "student_no": m.student.student_no, "group_key": m.group_key}
                for m in memberships
            ],
        )

        dm_text = render_dm_text(classroom.name, short_code, item.title, item.due_at, classroom.timezone)
        for m in memberships:
            assignment = Assignment.objects.create(
                notice=notice,
                student=m.student,
                classroom=classroom,
                target_group_at_publish=m.group_key,
            )
            if bot is None:
                continue
            contact_key = _contact_key_for(bot, m.student)
            if contact_key:
                OutboundJob.objects.create(
                    bot=bot,
                    notice=notice,
                    assignment=assignment,
                    revision=1,
                    kind=OutboundJob.KIND_INITIAL,
                    dedupe_key=f"initial/{assignment.id}/1",
                    target_type="direct",
                    target_key=contact_key,
                    text=dm_text,
                    run_at=now,
                )
            else:
                Issue.objects.create(
                    kind=Issue.KIND_NO_FRIEND,
                    bot=bot,
                    classroom_id=classroom.id,
                    notice_code=short_code,
                    detail=f"学生 {m.student.name}（{m.student.student_no}）尚未绑定有效好友，计入应收数并进入补联清单",
                )
            if remind_at:
                OutboundJob.objects.create(
                    bot=bot,
                    notice=notice,
                    assignment=assignment,
                    revision=1,
                    kind=OutboundJob.KIND_REMINDER,
                    dedupe_key=f"reminder/{assignment.id}/1/1",
                    target_type="direct",
                    target_key=contact_key or "",
                    text=dm_text,
                    run_at=remind_at,
                )

        if bot is not None:
            ack_text = render_ack_text(
                classroom.name, short_code, item.title, item.due_at, classroom.timezone, len(memberships)
            )
            OutboundJob.objects.create(
                bot=bot,
                notice=notice,
                revision=1,
                kind=OutboundJob.KIND_ACK,
                dedupe_key=f"ack/{notice.id}/1",
                target_type="group",
                target_key=source_event.conversation_key if source_event else "",
                text=ack_text,
                run_at=now,
            )

        AuditEvent.objects.create(
            actor=sender_key,
            classroom=classroom,
            action="notice.publish",
            object_ref=short_code,
            summary=f"发布「{item.title}」，应收 {len(memberships)} 人",
        )
    return notice
