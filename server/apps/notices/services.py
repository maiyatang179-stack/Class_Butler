"""通知域服务：模板渲染与进度统计。"""

from django.utils import timezone


def format_local(dt, tz_name: str) -> str:
    from zoneinfo import ZoneInfo

    local = dt.astimezone(ZoneInfo(tz_name))
    return f"{local.month}月{local.day}日{local.hour:02d}:{local.minute:02d}"


def render_dm_text(class_name: str, short_code: str, title: str, due_at, tz_name: str) -> str:
    return (
        f"【{class_name}｜{short_code}】请在{format_local(due_at, tz_name)}前{title}。"
        f"回复 {short_code} 收到 或 {short_code} 完成。"
    )


def render_reminder_text(class_name: str, short_code: str, title: str, due_at, tz_name: str) -> str:
    return f"【{class_name}｜{short_code}】提醒：请于{format_local(due_at, tz_name)}前{title}。"


def render_ack_text(class_name: str, short_code: str, title: str, due_at, tz_name: str, count: int) -> str:
    return (
        f"【{class_name}｜{short_code}】已发布：{title}，截止{format_local(due_at, tz_name)}，"
        f"应收 {count} 人。回复 {short_code} 收到 或 {short_code} 完成。"
    )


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

def cancel_notice(notice, actor: str) -> None:
    """取消：终止未发任务；取消后恢复服务也不会补发。"""
    from django.db import transaction

    from apps.delivery.models import OutboundJob
    from apps.roster.models import AuditEvent

    with transaction.atomic():
        notice.status = "cancelled"
        notice.save(update_fields=["status", "updated_at"])
        OutboundJob.objects.filter(
            notice=notice, state=OutboundJob.STATE_QUEUED
        ).update(state=OutboundJob.STATE_SKIPPED, last_error="通知已取消")
        AuditEvent.objects.create(
            actor=actor, classroom=notice.classroom,
            action="notice.cancel", object_ref=notice.short_code, summary="取消通知并终止未发任务",
        )


def close_notice(notice, actor: str) -> None:
    """归档：由班委主动触发；closed 后迟交回执仍可处理。"""
    from django.db import transaction

    from apps.roster.models import AuditEvent

    with transaction.atomic():
        notice.status = "closed"
        notice.save(update_fields=["status", "updated_at"])
        AuditEvent.objects.create(
            actor=actor, classroom=notice.classroom,
            action="notice.close", object_ref=notice.short_code, summary="归档通知",
        )


def add_recipient(notice, student, actor: str):
    """受众显式变更：增加收件人；名册日常变动不默默改动历史通知。"""
    from django.db import transaction

    from apps.notices.models import Assignment
    from apps.roster.models import AuditEvent, Membership

    with transaction.atomic():
        membership = Membership.objects.filter(
            classroom=notice.classroom, student=student, active=True
        ).first()
        if membership is None:
            raise ValueError("该学生不在本班有效名册中")
        assignment, created = Assignment.objects.update_or_create(
            notice=notice, student=student,
            defaults={
                "classroom": notice.classroom,
                "target_group_at_publish": membership.group_key,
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
    from django.db import transaction

    from apps.notices.models import Assignment
    from apps.roster.models import AuditEvent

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
    from django.db import transaction

    from apps.roster.models import AuditEvent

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
