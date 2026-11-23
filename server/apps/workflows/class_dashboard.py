"""console 查询组合：所有查询以授权班级集合为过滤起点，未命中一律 404。"""

from django.db.models import Count, OuterRef, Q, Subquery
from django.http import Http404
from django.utils import timezone

from apps.notices.models import Notice, NoticeRevision
from apps.notices.services import assignment_status, progress_counts
from apps.roster import selectors as roster_selectors
from apps.roster.permissions import managed_class_ids

get_authorized_class = roster_selectors.get_authorized_class
list_authorized_classes = roster_selectors.list_authorized_classes


def overdue_notices_for(user):
    """老师/学委待办：管理班级里已过截止时间且仍有人未完成的通知。"""
    ids = managed_class_ids(user)
    if not ids:
        return []
    now = timezone.now()
    pending_count = Count("assignment", filter=Q(
        assignment__done_at__isnull=True, assignment__revoked_at__isnull=True))
    notices = (Notice.objects.filter(classroom_id__in=ids, status=Notice.STATUS_ACTIVE)
               .annotate(due=Subquery(NoticeRevision.objects.filter(
                   notice=OuterRef("pk"), revision=OuterRef("current_revision")).values("due_at")[:1]),
                   title_text=Subquery(NoticeRevision.objects.filter(
                       notice=OuterRef("pk"), revision=OuterRef("current_revision")).values("title")[:1]),
                   pending=pending_count)
               .filter(due__lt=now, pending__gt=0)
               .select_related("classroom").order_by("due")[:50])
    return [{"classroom": n.classroom, "classroom_id": n.classroom_id,
             "notice": n, "title": n.title_text, "pending": n.pending} for n in notices]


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

    assignments = [
        {"assignment": a, "status": assignment_status(a)}
        for a in notice.assignment_set.select_related("student").order_by("student__student_no")
    ]
    return {"revisions": revisions, "assignments": assignments, "counts": progress_counts(notice)}
