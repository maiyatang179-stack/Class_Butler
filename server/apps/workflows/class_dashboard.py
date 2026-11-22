"""console 查询组合：所有查询以授权班级集合为过滤起点，未命中一律 404。"""

from django.db.models import Exists, OuterRef
from django.http import Http404

from apps.delivery.models import InboxEvent, Issue, OutboundJob
from apps.notices.models import Notice
from apps.notices.services import progress_counts
from apps.roster import selectors as roster_selectors
from apps.roster.models import RoomBinding

get_authorized_class = roster_selectors.get_authorized_class
list_authorized_classes = roster_selectors.list_authorized_classes


def class_summary(classroom) -> dict:
    bindings = list(RoomBinding.objects.filter(classroom=classroom, active=True).select_related("bot"))
    bots = {b.bot for b in bindings}
    from apps.delivery.models import GatewaySession
    from apps.delivery.services import connection_status

    connections = []
    for bot in bots:
        conn = connection_status(bot)
        session = GatewaySession.objects.filter(bot=bot).order_by("-epoch").first()
        conn["adapter_mode"] = session.adapter_mode if session else ""
        connections.append(conn)
    backlog = OutboundJob.objects.filter(
        notice__classroom=classroom, state=OutboundJob.STATE_QUEUED
    ).count()
    open_issues = Issue.objects.filter(classroom_id=classroom.id, status=Issue.STATUS_OPEN).count()
    last_group_event = (
        InboxEvent.objects.filter(Exists(RoomBinding.objects.filter(
            classroom=classroom, active=True, bot_id=OuterRef("bot_id"), room_key=OuterRef("conversation_key")
        )), chat_type="group")
        .order_by("-received_at")
        .first()
    )
    last_dm = (
        OutboundJob.objects.filter(
            notice__classroom=classroom,
            kind=OutboundJob.KIND_INITIAL,
            state=OutboundJob.STATE_ACCEPTED,
        )
        .order_by("-updated_at")
        .first()
    )
    return {
        "classroom": classroom,
        "bindings": bindings,
        "connections": connections,
        "backlog": backlog,
        "open_issues": open_issues,
        "last_group_event": last_group_event.received_at if last_group_event else None,
        "last_dm": last_dm.updated_at if last_dm else None,
    }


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
    assignments = []
    for a in (
        notice.assignment_set.select_related("student").order_by("student__student_no")
    ):
        from apps.notices.services import assignment_status

        assignments.append({"assignment": a, "status": assignment_status(a)})
    return {"revisions": revisions, "assignments": assignments, "counts": progress_counts(notice)}


def class_issues(classroom):
    return list(
        Issue.objects.filter(classroom_id=classroom.id)
        .select_related("bot")
        .order_by("status", "-created_at")[:200]
    )
