"""console 查询组合：所有查询以授权班级集合为过滤起点，未命中一律 404。"""

from django.http import Http404

from apps.notices.models import Notice
from apps.notices.services import progress_counts
from apps.roster import selectors as roster_selectors

get_authorized_class = roster_selectors.get_authorized_class
list_authorized_classes = roster_selectors.list_authorized_classes


def class_summary(classroom) -> dict:
    return {"classroom": classroom}


def class_notices(classroom):
    notices = []
    for notice in Notice.objects.filter(classroom=classroom).order_by("-created_at")[:100]:
        notices.append({"notice": notice, "revision": notice.noticerevision_set.filter(revision=notice.current_revision).first(),
                        "counts": progress_counts(notice)})
    return notices


def notice_or_404(classroom, code: str) -> Notice:
    try:
        return Notice.objects.get(short_code=code, classroom=classroom)
    except Notice.DoesNotExist as e:
        raise Http404 from e


def notice_detail_data(notice) -> dict:
    revisions = list(
        notice.noticerevision_set.order_by("revision").values(
            "revision", "title", "due_at", "remind_at", "revision_reason", "created_at"
        )
    )
    from apps.notices.services import assignment_status

    assignments = [
        {"assignment": a, "status": assignment_status(a)}
        for a in notice.assignment_set.select_related("student").order_by("student__student_no")
    ]
    return {"revisions": revisions, "assignments": assignments, "counts": progress_counts(notice)}
