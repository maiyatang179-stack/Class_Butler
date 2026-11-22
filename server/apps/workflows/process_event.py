"""入站事件分发：锁定事件行，按 chat_type 分发，业务成功与 applied 同事务提交。"""

import logging
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.delivery.models import InboxEvent
from apps.roster.models import ClassRole, GroupPlan, Membership, RoomBinding
from apps.workflows.publish_notice import PublishError, PublishItem, publish_notice

WEEKDAY_NAMES = {"周一": 0, "周二": 1, "周三": 2, "周四": 3, "周五": 4, "周六": 5, "周日": 6, "周天": 6}

COMMAND_PATTERN = re.compile(
    r"^(?P<audience>[^，。,]+?)"
    r"(?P<weekday>周[一二三四五六日天])?"
    r"(?P<hour>\d{1,2})点前交(?P<title>[^，。,]+?)"
    r"(?:，提前(?P<remind>\d+|[一两二三四五六七八九十]+)小时提醒)?[。.．]?$"
)

REVISE_PATTERN = re.compile(
    r"^(?P<target>[^，。,]+?)再?延期到(?P<next>下)?周(?P<wd>[一二三四五六日天])(?P<hour>\d{1,2})点前?[。.．]?$"
)

CN_DIGITS = {"一": 1, "两": 2, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}


def known_groups(classroom) -> list[str]:
    plan = GroupPlan.objects.filter(classroom=classroom, active=True).first()
    if plan:
        return plan.names
    return list(
        Membership.objects.filter(classroom=classroom, active=True)
        .exclude(group_key="")
        .values_list("group_key", flat=True)
        .distinct()
    )


def resolve_due_at(occurred_at: datetime, weekday: str, hour: int, tz_name: str, next_week: bool = False) -> datetime:
    """以原消息发送时间和班级时区解释“周四18点”这类相对时间；“下周一”额外加一周。"""
    local = occurred_at.astimezone(ZoneInfo(tz_name))
    target_wd = WEEKDAY_NAMES[weekday]
    days_ahead = (target_wd - local.weekday()) % 7
    if days_ahead == 0 and (local.hour, local.minute) >= (hour, 0):
        days_ahead = 7
    if next_week:
        days_ahead += 7
    due_local = local.replace(hour=hour, minute=0, second=0, microsecond=0) + timedelta(days=days_ahead)
    return due_local.astimezone(ZoneInfo("UTC"))


def parse_command(text: str, occurred_at: datetime, classroom) -> PublishItem | None:
    """确定性指令解析（阶段 2 占位，阶段 4 由 interpretation 适配器替换）。

    仅解析标题、时间、对象都明确的指令；信息不全返回 None 保留草稿问题。
    """
    match = COMMAND_PATTERN.match(text.strip())
    if not match:
        return None
    audience = match.group("audience").strip()
    title = match.group("title").strip()
    weekday = match.group("weekday")
    hour = int(match.group("hour"))
    if not weekday or not (0 <= hour <= 23):
        return None
    remind_raw = match.group("remind")
    remind_minutes = None
    if remind_raw:
        remind_hours = CN_DIGITS.get(remind_raw)
        if remind_hours is None:
            remind_hours = int(remind_raw)
        remind_minutes = remind_hours * 60

    groups = known_groups(classroom)
    if audience in groups:
        audience_type, audience_label = "group", audience
    elif audience in ("全班", "全体", "各位同学"):
        audience_type, audience_label = "class", ""
    else:
        return None

    due_at = resolve_due_at(occurred_at, weekday, hour, classroom.timezone)
    return PublishItem(
        title=f"提交{title}",
        audience_type=audience_type,
        audience_label=audience_label,
        due_at=due_at,
        remind_before_minutes=remind_minutes,
        evidence=text.strip(),
    )


def _claimable(now):
    timeout = max(120, int(settings.MODEL_TIMEOUT_SECONDS * 3))
    stale = Q(processing_started_at__isnull=True) | Q(
        processing_started_at__lte=now - timedelta(seconds=timeout)
    )
    return Q(status=InboxEvent.STATUS_RECEIVED) | (Q(status=InboxEvent.STATUS_PROCESSING) & stale)


def process_pending_events(limit: int = 50) -> list:
    events = list(InboxEvent.objects.filter(_claimable(timezone.now())).order_by("received_at")[:limit])
    return [process_event(event) for event in events]


def process_event(event: InboxEvent) -> str:
    """在数据库事务外解析；过期的处理者不能提交新持有者的任务。"""
    with transaction.atomic():
        event = InboxEvent.objects.select_for_update().get(pk=event.pk)
        now = timezone.now()
        if not InboxEvent.objects.filter(_claimable(now), pk=event.pk).exists():
            return event.status
        event.processing_attempt += 1
        attempt = event.processing_attempt
        event.processing_started_at = now
        event.status = InboxEvent.STATUS_PROCESSING
        event.save(update_fields=["status", "processing_started_at", "processing_attempt"])

    try:
        parsed = _maybe_ai_parse(event) if event.chat_type == "group" and event.mentioned_bot else None
        with transaction.atomic():
            event = InboxEvent.objects.select_for_update().get(pk=event.pk)
            if event.status != InboxEvent.STATUS_PROCESSING or event.processing_attempt != attempt:
                return event.status
            event.status = _dispatch(event, parsed)
            if parsed is not None:
                event.recognition = ("AI · " + parsed._verified_model)[:255] if parsed._verified_model else "待复核"
            elif event.chat_type == "group" and event.status == InboxEvent.STATUS_APPLIED:
                event.recognition = "规则"
            event.processed_at = timezone.now()
            event.save(update_fields=["status", "processed_at", "recognition"])
            return event.status
    except Exception:
        logging.getLogger(__name__).exception("入站事件处理失败 event=%s attempt=%s", event.pk, attempt)
        if attempt >= 3:
            InboxEvent.objects.filter(pk=event.pk, processing_attempt=attempt,
                                      status=InboxEvent.STATUS_PROCESSING).update(
                status=InboxEvent.STATUS_NEEDS_REVIEW, processed_at=timezone.now()
            )
        return InboxEvent.objects.values_list("status", flat=True).get(pk=event.pk)


def _maybe_ai_parse(event: InboxEvent):
    """确定性规则优先；失败且消息来自绑定群的授权发布人时，事务外调用解析模型。

    模型超时、格式异常、证据不符统一降级为草稿，供班委手工补全。
    """
    from apps.interpretation.providers.http_model import get_provider
    from apps.interpretation.schemas import ExtractRequest, degraded_result, validate_result

    text = event.text.strip()
    if REVISE_PATTERN.match(text):
        return None
    binding = (
        RoomBinding.objects.filter(bot=event.bot, room_key=event.conversation_key, active=True)
        .select_related("classroom")
        .first()
    )
    if binding is None:
        return None
    if not ClassRole.objects.filter(
        classroom=binding.classroom, bot=event.bot, sender_key=event.sender_key
    ).exists():
        return None
    occurred_at = datetime.fromisoformat(event.payload["occurred_at"]) if event.payload.get(
        "occurred_at"
    ) else timezone.now()
    if parse_command(text, occurred_at, binding.classroom) is not None:
        return None
    request = ExtractRequest(
        text=text,
        sent_at=occurred_at,
        timezone=binding.classroom.timezone,
        known_groups=known_groups(binding.classroom),
    )
    try:
        result = get_provider().extract(request)
        return validate_result(request, result)
    except Exception:
        return degraded_result("模型调用异常或输出未通过校验")


def _dispatch(event: InboxEvent, pre_parsed=None) -> str:
    if event.chat_type == "direct":
        from apps.workflows.apply_receipt import handle_receipt_event

        return handle_receipt_event(event)

    if not event.mentioned_bot:
        return InboxEvent.STATUS_IGNORED

    binding = (
        RoomBinding.objects.filter(bot=event.bot, room_key=event.conversation_key, active=True)
        .select_related("classroom")
        .first()
    )
    if binding is None:
        return InboxEvent.STATUS_IGNORED

    if not ClassRole.objects.filter(
        classroom=binding.classroom, bot=event.bot, sender_key=event.sender_key
    ).exists():
        return InboxEvent.STATUS_IGNORED

    occurred_at = datetime.fromisoformat(event.payload.get("occurred_at")) if event.payload.get(
        "occurred_at"
    ) else timezone.now()

    revise_match = REVISE_PATTERN.match(event.text.strip())
    if revise_match:
        return _handle_revise_command(event, binding, occurred_at, revise_match)

    item = parse_command(event.text, occurred_at, binding.classroom)
    if item is not None:
        try:
            publish_notice(
                classroom_id=binding.classroom_id,
                bot=event.bot,
                sender_key=event.sender_key,
                source_event=event,
                item=item,
            )
        except PublishError:
            return InboxEvent.STATUS_NEEDS_REVIEW
        return InboxEvent.STATUS_APPLIED

    if pre_parsed is not None:
        return _apply_ai_result(event, binding, pre_parsed)
    return InboxEvent.STATUS_NEEDS_REVIEW


def _send_clarify(event: InboxEvent, text: str) -> None:
    from apps.delivery.models import OutboundJob

    OutboundJob.objects.create(
        bot=event.bot,
        revision=1,
        kind=OutboundJob.KIND_CLARIFY,
        dedupe_key=f"clarify/{event.id}",
        target_type="group",
        target_key=event.conversation_key,
        text=text,
        run_at=timezone.now(),
    )


def _create_draft(event: InboxEvent, binding, questions: list) -> object:
    """信息不全时保留草稿：不落通知任务，pending_questions 待班委手工补全。"""
    import uuid as uuid_mod

    from apps.notices.models import Notice

    return Notice.objects.create(
        classroom=binding.classroom,
        short_code=f"DRAFT-{uuid_mod.uuid4().hex[:8]}",
        status=Notice.STATUS_DRAFT,
        created_by=event.sender_key,
        source_event=event,
        pending_questions=questions,
    )


def _apply_ai_result(event: InboxEvent, binding, result) -> str:
    if result.intent == "publish":
        if len(result.items) == 1:
            ai = result.items[0]
            item = PublishItem(
                title=ai.title,
                audience_type=ai.audience_type,
                audience_label=ai.audience_label,
                due_at=ai.due_at,
                remind_before_minutes=ai.remind_before_minutes,
                evidence=ai.evidence,
            )
            try:
                publish_notice(
                    classroom_id=binding.classroom_id,
                    bot=event.bot,
                    sender_key=event.sender_key,
                    source_event=event,
                    item=item,
                )
                return InboxEvent.STATUS_APPLIED
            except PublishError:
                pass
        questions = [f"事项「{i.title}」待确认发布（对象：{i.audience_label or '全班'}）" for i in result.items]
        _create_draft(event, binding, questions)
        preview = "\n".join(
            f"- {i.title}（{i.audience_label or '全班'}）" for i in result.items
        )
        _send_clarify(event, f"已生成草稿，请班委在网站确认发布：\n{preview}")
        return InboxEvent.STATUS_APPLIED

    if result.intent == "revise":
        return _apply_ai_revise(event, binding, result)

    if result.intent in ("cancel", "query"):
        _send_clarify(event, "该操作请班委在管理网站完成，或补充更明确的指令。")
        return InboxEvent.STATUS_APPLIED

    _create_draft(event, binding, result.questions)
    _send_clarify(event, "\n".join(result.questions))
    return InboxEvent.STATUS_APPLIED


def _apply_ai_revise(event: InboxEvent, binding, result) -> str:
    """AI 修订：只输出原文给出的变更字段与目标；歧义列候选，原通知不变。"""
    from apps.notices.models import Notice
    from apps.workflows.revise_notice import ReviseError, revise_notice

    target = (result.target_hint or "").strip()
    notices = list(
        Notice.objects.filter(
            classroom=binding.classroom,
            status=Notice.STATUS_ACTIVE,
            noticerevision__title__contains=target,
        )
        .distinct()
        .order_by("created_at")
    )
    if not notices:
        _send_clarify(event, f"未找到本班包含「{target}」的进行中事项，请核对事项名称。")
        return InboxEvent.STATUS_APPLIED
    if len(notices) > 1:
        lines = [f"找到 {len(notices)} 项包含「{target}」的事项，请指明具体事项："]
        for i, n in enumerate(notices, 1):
            current = n.noticerevision_set.filter(revision=n.current_revision).first()
            lines.append(f"{i}. {n.short_code} {current.title if current else ''}")
        _send_clarify(event, "\n".join(lines))
        return InboxEvent.STATUS_APPLIED

    changes = {}
    if result.changes and result.changes.due_at:
        changes["due_at"] = result.changes.due_at
    if result.changes and result.changes.title:
        changes["title"] = result.changes.title
    if not changes:
        _send_clarify(event, "请说明需要变更的具体内容（如新的截止时间）。")
        return InboxEvent.STATUS_APPLIED
    changes["reason"] = event.text.strip()
    try:
        revise_notice(
            notice_id=notices[0].id,
            bot=event.bot,
            actor=event.sender_key,
            changes=changes,
            room_key=event.conversation_key,
        )
    except ReviseError:
        return InboxEvent.STATUS_NEEDS_REVIEW
    return InboxEvent.STATUS_APPLIED


def _handle_revise_command(event, binding, occurred_at, match) -> str:
    """群内修改：按群限定班级，显式标题匹配；同班重名事项列候选，原通知不变。"""
    from apps.delivery.models import OutboundJob
    from apps.notices.models import Notice
    from apps.workflows.revise_notice import ReviseError, revise_notice

    target = match.group("target").strip()
    notices = list(
        Notice.objects.filter(
            classroom=binding.classroom,
            status=Notice.STATUS_ACTIVE,
            noticerevision__title__contains=target,
        )
        .distinct()
        .order_by("created_at")
    )
    now = timezone.now()
    if not notices:
        OutboundJob.objects.create(
            bot=event.bot, revision=1, kind=OutboundJob.KIND_CLARIFY,
            dedupe_key=f"clarify/{event.id}",
            target_type="group", target_key=event.conversation_key,
            text=f"未找到本班包含「{target}」的进行中事项，请核对事项名称。",
            run_at=now,
        )
        return InboxEvent.STATUS_APPLIED
    if len(notices) > 1:
        lines = [f"找到 {len(notices)} 项包含「{target}」的事项，请指明具体事项与新的截止时间："]
        for i, n in enumerate(notices, 1):
            current = n.noticerevision_set.filter(revision=n.current_revision).first()
            lines.append(f"{i}. {n.short_code} {current.title if current else ''}")
        OutboundJob.objects.create(
            bot=event.bot, revision=1, kind=OutboundJob.KIND_CLARIFY,
            dedupe_key=f"clarify/{event.id}",
            target_type="group", target_key=event.conversation_key,
            text="\n".join(lines), run_at=now,
        )
        return InboxEvent.STATUS_APPLIED

    notice = notices[0]
    new_due = resolve_due_at(
        occurred_at, f"周{match.group('wd')}", int(match.group("hour")),
        binding.classroom.timezone, next_week=bool(match.group("next")),
    )
    try:
        revise_notice(
            notice_id=notice.id,
            bot=event.bot,
            actor=event.sender_key,
            changes={"due_at": new_due, "reason": event.text.strip()},
            room_key=event.conversation_key,
        )
    except ReviseError:
        return InboxEvent.STATUS_NEEDS_REVIEW
    return InboxEvent.STATUS_APPLIED
