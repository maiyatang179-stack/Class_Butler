"""管理页面发起的班内写操作。"""

from apps.notices.services import cancel_notice, close_notice, manual_mark

__all__ = ["cancel_notice", "close_notice", "mark_assignment"]


def mark_assignment(notice, assignment_id, mark, actor):
    assignment = notice.assignment_set.filter(pk=assignment_id, classroom=notice.classroom).first()
    if assignment is None:
        return False
    manual_mark(assignment, mark, actor)
    return True
