"""管理页面发起的班内写操作。"""
import uuid

from django.db import transaction
from django.utils import timezone

from apps.delivery.models import Issue
from apps.delivery.services import resolve_issue
from apps.notices.services import cancel_notice, close_notice, manual_mark

__all__ = ["cancel_notice", "close_notice", "mark_assignment", "remind", "resolve_class_issue"]


def mark_assignment(notice, assignment_id, mark, actor):
    assignment = notice.assignment_set.filter(pk=assignment_id, classroom=notice.classroom).first()
    if assignment is None:
        return False
    manual_mark(assignment, mark, actor)
    return True


def resolve_class_issue(classroom, issue_id, resolution, actor, resend):
    issue = Issue.objects.filter(pk=issue_id, classroom_id=classroom.pk).first()
    if issue is None:
        return False
    resolve_issue(issue, resolution=resolution, actor=actor, resend=resend)
    return True


@transaction.atomic
def remind(classroom, notice, bot, operation_key):
    from apps.delivery.models import OutboundJob
    from apps.notices.services import render_reminder_text
    from apps.roster.models import ContactBinding

    operation_key = operation_key or uuid.uuid4().hex
    targets = notice.assignment_set.filter(revoked_at__isnull=True, done_at__isnull=True).select_related("student")
    latest = notice.noticerevision_set.filter(revision=notice.current_revision).first()
    text = render_reminder_text(
        classroom.name, notice.short_code, latest.title if latest else "", latest.due_at, classroom.timezone
    ) if latest else f"【{classroom.name}｜{notice.short_code}】请尽快完成。"
    for assignment in targets:
        binding = ContactBinding.objects.filter(
            bot=bot, student=assignment.student, status=ContactBinding.STATUS_VERIFIED
        ).first()
        if binding is None:
            continue
        OutboundJob.objects.get_or_create(
            dedupe_key=f"remind/{notice.id}/{notice.current_revision}/{operation_key}/{assignment.id}",
            defaults={
                "bot": bot,
                "notice": notice,
                "assignment": assignment,
                "revision": notice.current_revision,
                "kind": OutboundJob.KIND_REMINDER,
                "target_type": "direct",
                "target_key": binding.contact_key,
                "text": text,
                "run_at": timezone.now(),
            },
        )
