"""管理页面发起的班内写操作。"""

from django.db import transaction

from apps.notices import services as notice_services
from apps.notices.models import Notice
from apps.notices.services import close_notice, manual_mark
from apps.workflows.direct_messages import notify_students

__all__ = ["cancel_notice", "close_notice", "mark_assignment"]


def cancel_notice(notice, actor: str, actor_user) -> bool:
    """取消通知并给未完成的学生发取消私聊，二者同一事务原子生效。

    事务里用 select_for_update 重新读取通知：状态已不是 active
    （已取消或已归档）时直接返回 False，不写审计、不发私聊，
    调用方据此返回 409。
    """
    with transaction.atomic():
        locked = Notice.objects.select_for_update().get(pk=notice.pk)
        if locked.status != Notice.STATUS_ACTIVE:
            notice.status = locked.status
            return False
        notice_services.cancel_notice(locked, actor)
        notify_students(notice=locked, kind="cancel")
        notice.status = Notice.STATUS_CANCELLED
        return True


def mark_assignment(notice, assignment_id, mark, actor):
    assignment = notice.assignment_set.filter(pk=assignment_id, classroom=notice.classroom).first()
    if assignment is None:
        return False
    manual_mark(assignment, mark, actor)
    return True


def missing_recipients(notice):
    from apps.roster.models import Membership, TeamMember
    members = Membership.objects.filter(classroom=notice.classroom, active=True)
    if notice.status != Notice.STATUS_ACTIVE:
        return members.none()
    revision = notice.noticerevision_set.order_by("revision").first()
    if revision.audience_label:
        members = members.filter(pk__in=TeamMember.objects.filter(
            plan=revision.team_plan, team__name=revision.audience_label,
        ).values("membership_id"))
    return members.exclude(student_id__in=notice.assignment_set.filter(revoked_at__isnull=True).values("student_id"))


def send_to_new_members(notice, actor):
    """补发：新增收件人发 kind=new 私聊，恢复的收件人发 kind=change 私聊。

    恢复的 Assignment 复用原行，发布时 new 私聊已发过、受唯一约束
    限制补发不出去，改发“你已重新加入”（第 8 批 REQ-D-02）。
    """
    from apps.workflows.direct_messages import send_rejoin_message

    with transaction.atomic():
        locked = Notice.objects.select_for_update().get(pk=notice.pk)
        existing = set(locked.assignment_set.values_list("pk", flat=True))
        new_ids = []
        for member in missing_recipients(locked).select_related("student"):
            assignment = notice_services.add_recipient(locked, member.student, actor)
            if assignment.pk in existing:
                send_rejoin_message(notice=locked, assignment=assignment)
            else:
                new_ids.append(assignment.pk)
        return notify_students(notice=locked, kind="new", assignment_ids=new_ids)
