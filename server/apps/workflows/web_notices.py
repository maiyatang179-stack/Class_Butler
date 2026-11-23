import logging

from django.db.models import F, OuterRef, Subquery
from django.utils import timezone

from apps.interpretation.configuration import AI_UNCONFIGURED_MESSAGE, active_configuration
from apps.interpretation.providers.http_model import get_provider
from apps.interpretation.schemas import ExtractRequest, degraded_result, validate_result
from apps.notices.models import Assignment, NoticeRevision
from apps.roster.models import GroupPlan, Membership
from apps.workflows.notification_agent import (
    choose_reminder,
    explicit_notice,
    known_groups,
    parse_command,
    prepare,
)


def personal(user):
    rooms = Membership.objects.filter(student__web_user=user, active=True).values("classroom_id")
    return Assignment.objects.filter(student__web_user=user, classroom_id__in=rooms, revoked_at__isnull=True)


def with_revision(rows):
    rev = NoticeRevision.objects.filter(notice_id=OuterRef("notice_id"), revision=OuterRef("notice__current_revision"))
    return rows.annotate(title=Subquery(rev.values("title")[:1]), due=Subquery(rev.values("due_at")[:1]),
                         reminder=Subquery(rev.values("remind_at")[:1]))


def preview(text, room, sent_at):
    text, decisions = prepare(text)
    plan_id = GroupPlan.objects.filter(classroom=room, active=True).values_list("pk", flat=True).first()
    item = explicit_notice(text, room, sent_at) or parse_command(text, sent_at, room)
    source = "指令解析"
    if item is None:
        config = active_configuration()
        if not config.ready:
            return {"question": AI_UNCONFIGURED_MESSAGE}
        request = ExtractRequest(text=text, sent_at=sent_at, timezone=room.timezone,
                                 known_groups=known_groups(room))
        try:
            parsed = get_provider().extract(request)
            parsed = validate_result(request, parsed)
        except Exception:
            logging.getLogger(__name__).exception("模型解析失败 class=%s", room.pk)
            parsed = degraded_result("模型调用异常或输出未通过校验")
        if parsed.intent != "publish" or len(parsed.items) != 1:
            return {"question": " ".join(parsed.questions) or "请每次确认一个事项，并核对对象和时间。"}
        item = parsed.items[0]
        source = f"AI · {parsed._verified_model}" if parsed._verified_model else "助手解析"
    return choose_reminder({"decisions": decisions, "group_plan_id": plan_id, "source": source, "title": item.title, "audience_type": item.audience_type, "audience_label": item.audience_label,
            "due_at": timezone.localtime(item.due_at).strftime("%Y-%m-%dT%H:%M"),
            "remind_before_minutes": item.remind_before_minutes}, sent_at)


def current_revisions(notice_ids):
    return {r.notice_id: r for r in NoticeRevision.objects.filter(
        notice_id__in=notice_ids, revision=F("notice__current_revision"))}
