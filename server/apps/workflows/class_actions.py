"""管理页面发起的班内写操作。"""

from django.db import transaction

from apps.notices.services import close_notice, manual_mark
from apps.workflows.direct_messages import notify_students

__all__ = ["cancel_notice", "close_notice", "mark_assignment"]


def cancel_notice(notice, actor: str, actor_user) -> None:
    """取消通知并给未完成的学生发取消私聊，二者同一事务原子生效。"""
    with transaction.atomic():
        from apps.notices.services import cancel_notice as services_cancel_notice

        services_cancel_notice(notice, actor)
        notify_students(notice=notice, kind="cancel")


def mark_assignment(notice, assignment_id, mark, actor):
    assignment = notice.assignment_set.filter(pk=assignment_id, classroom=notice.classroom).first()
    if assignment is None:
        return False
    manual_mark(assignment, mark, actor)
    return True
