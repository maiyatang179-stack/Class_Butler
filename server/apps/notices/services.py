"""通知域服务：进度统计与通知状态操作。"""

from zoneinfo import ZoneInfo

from django.db import transaction
from django.utils import timezone

from apps.notices.models import Assignment
from apps.roster.models import AuditEvent, Membership
from apps.roster.selectors import active_class_plan, team_of


def format_local(dt, tz_name: str) -> str:
    local = dt.astimezone(ZoneInfo(tz_name))
    return f"{local.month}月{local.day}日{local.hour:02d}:{local.minute:02d}"


def render_change_text(class_name: str, short_code: str, title: str, due_at, tz_name: str) -> str:
    return f"【{class_name}｜{short_code}】事项「{title}」已变更，最新截止时间：{format_local(due_at, tz_name)}。"


def progress_counts(notice) -> dict:
    """进度口径：有效应收数 = 未撤销 assignment 数；三项相加等于应收数。"""

    base = notice.assignment_set.filter(revoked_at__isnull=True)
    total = base.count()
    done = base.filter(done_at__isnull=False).count()
    acked = base.filter(done_at__isnull=True, ack_at__isnull=False).count()
    pending = total - done - acked
    return {"expected": total, "done": done, "acked": acked, "pending": pending}


def assignment_status(assignment) -> str:
    if assignment.revoked_at is not None:
        return "已撤销"
    if assignment.done_at is not None:
        return "自报完成"
    if assignment.ack_at is not None:
        return "已确认待完成"
    return "未确认"

def _deactivate_temp_plan(notice) -> None:
    """6B REQ-F-05：通知取消/归档时，它的临时组队方案随之失效。"""
    plan = notice.team_plan
    if plan is not None and plan.scope == "notice" and plan.active:
        plan.active = False
        plan.closed_at = timezone.now()
        plan.save(update_fields=["active", "closed_at"])


def cancel_notice(notice, actor: str) -> None:
    """取消通知，已取消的通知不再提醒。"""
    with transaction.atomic():
        notice.status = "cancelled"
        notice.save(update_fields=["status", "updated_at"])
        _deactivate_temp_plan(notice)
        AuditEvent.objects.create(
            actor=actor, classroom=notice.classroom,
            action="notice.cancel", object_ref=notice.short_code, summary="取消通知",
        )


def close_notice(notice, actor: str) -> None:
    """归档：不再接受回执，也不再提醒。"""

    with transaction.atomic():
        notice.status = "closed"
        notice.save(update_fields=["status", "updated_at"])
        _deactivate_temp_plan(notice)
        AuditEvent.objects.create(
            actor=actor, classroom=notice.classroom,
            action="notice.close", object_ref=notice.short_code, summary="归档通知",
        )


def add_recipient(notice, student, actor: str):
    """受众显式变更：增加收件人；名册日常变动不默默改动历史通知。"""

    with transaction.atomic():
        membership = Membership.objects.filter(
            classroom=notice.classroom, student=student, active=True
        ).first()
        if membership is None:
            raise ValueError("该学生不在本班有效名册中")
        plan = active_class_plan(notice.classroom)
        team = team_of(membership, plan) if plan is not None else None
        assignment, created = Assignment.objects.update_or_create(
            notice=notice, student=student,
            defaults={
                "classroom": notice.classroom,
                "target_group_at_publish": team.name if team is not None else "",
                "revoked_at": None,
            },
        )
        AuditEvent.objects.create(
            actor=actor, classroom=notice.classroom, action="notice.add_recipient",
            object_ref=f"{notice.short_code}:{student.student_no}",
            summary="显式增加收件人" if created else "恢复已移除收件人",
        )
        return assignment


def remove_recipient(notice, student, actor: str):
    """受众显式变更：移除收件人 → revoked_at 标记，进度统计随之更新且可追溯。"""

    with transaction.atomic():
        updated = Assignment.objects.filter(notice=notice, student=student, revoked_at__isnull=True).update(
            revoked_at=timezone.now()
        )
        AuditEvent.objects.create(
            actor=actor, classroom=notice.classroom, action="notice.remove_recipient",
            object_ref=f"{notice.short_code}:{student.student_no}",
            summary="显式移除收件人" if updated else "移除操作未命中有效收件人",
        )
        return updated


def manual_mark(assignment, mark: str, actor: str):
    """老师人工更正回执记录：写审计（操作者/对象/变更摘要）。"""

    with transaction.atomic():
        before = assignment_status(assignment)
        now = timezone.now()
        if mark == "done":
            assignment.done_at = now
            if assignment.ack_at is None:
                assignment.ack_at = now
        elif mark == "ack":
            assignment.ack_at = now
        elif mark == "reset":
            assignment.ack_at = None
            assignment.done_at = None
        assignment.save(update_fields=["ack_at", "done_at"])
        AuditEvent.objects.create(
            actor=actor, classroom=assignment.classroom,
            action="receipt.manual_mark",
            object_ref=f"{assignment.notice.short_code}:{assignment.student.student_no}",
            summary=f"人工更正回执：{before} → {assignment_status(assignment)}",
        )
        return assignment
