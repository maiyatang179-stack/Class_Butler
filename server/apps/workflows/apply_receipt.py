"""回执处理：私聊限定、三级选择顺序、进度状态转换（首达优先）。"""

import re
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.delivery.models import InboxEvent, OutboundJob, ReplyChoice
from apps.notices.models import Assignment, Notice
from apps.notices.services import assignment_status
from apps.roster.models import ContactBinding

SHORT_CODE_RE = re.compile(r"([A-Z]{2,4}-\d{1,4})")
CHOICE_RE = re.compile(r"^第\s*([0-9一二两三四五六七八九十]+)\s*[项个条]")
CN_NUM = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
DONE_RE = re.compile(r"(?:我)?(?:(?:已经|已)?(?:完成|做完|搞定|交完)(?:了)?|(?:已交|已提交|交了|提交了))")
ACK_RE = re.compile(r"(?:我)?(?:已经|已)?(?:收到|确认|知道|知晓)(?:了)?")


def _parse_num(raw: str) -> int:
    if raw.isdecimal():
        return int(raw) if len(raw) < 8 else 0
    if raw in CN_NUM:
        return CN_NUM[raw]
    tens, separator, ones = raw.partition("十")
    if separator and (not tens or tens in CN_NUM) and (not ones or ones in CN_NUM):
        return CN_NUM.get(tens, 1) * 10 + CN_NUM.get(ones, 0)
    return 0


def _send_dm(event: InboxEvent, text: str) -> None:
    now = timezone.now()
    OutboundJob.objects.create(
        bot=event.bot,
        notice=None,
        revision=1,
        kind=OutboundJob.KIND_ACK,
        dedupe_key=f"receipt-ack/{event.id}",
        target_type="direct",
        target_key=event.conversation_key,
        text=text,
        run_at=now,
    )


def _current_title(assignment: Assignment) -> str:
    revision = assignment.notice.noticerevision_set.filter(
        revision=assignment.notice.current_revision
    ).first()
    return revision.title if revision else ""


def handle_receipt_event(event: InboxEvent) -> str:
    """私聊限定：仅 direct 计为个人回执；群消息中的“收到”不计（由 process_event 分发保证）。"""
    with transaction.atomic():
        binding = (
            ContactBinding.objects.select_for_update(of=("self",)).filter(
                bot=event.bot, contact_key=event.sender_key, status=ContactBinding.STATUS_VERIFIED
            )
            .select_related("student")
            .first()
        )
        if binding is None:
            _send_dm(event, "您的微信尚未与学籍信息绑定，请联系班委完成身份核对后再使用回执功能。")
            return InboxEvent.STATUS_APPLIED
        student = binding.student
        text = event.text.strip()
        now = timezone.now()

        code = SHORT_CODE_RE.search(text)
        if code:
            return _apply_by_code(event, student, code.group(1), text, now)
        choice = CHOICE_RE.match(text)
        if choice:
            return _apply_by_choice(event, student, _parse_num(choice.group(1)), now)
        return _apply_by_candidates(event, student, text, now)


def _apply_by_code(event: InboxEvent, student, short_code: str, text: str, now) -> str:
    """① 显式短码：校验该生拥有此 assignment；无权/不存在编号使用相同提示。"""
    assignment = (
        Assignment.objects.filter(
            notice__short_code=short_code,
            student=student,
            revoked_at__isnull=True,
            notice__status__in=[Notice.STATUS_ACTIVE, Notice.STATUS_CLOSED],
        )
        .select_related("notice", "notice__classroom")
        .first()
    )
    if assignment is None:
        _send_dm(event, "未找到您名下该编号的事项，请核对短码后重新回复。")
        return InboxEvent.STATUS_APPLIED
    return _mark_progress(event, assignment, text, now)


def _apply_by_choice(event: InboxEvent, student, n: int, now) -> str:
    """② 有效编号选择：检索最新 reply_choice，10 分钟内且未使用才定位。"""
    choice = (
        ReplyChoice.objects.filter(bot=event.bot, sender_key=event.sender_key, superseded=False)
        .order_by("-created_at")
        .first()
    )
    if choice is None or choice.used_at is not None or now > choice.expires_at:
        _send_dm(event, "候选列表已过期，请回发事项短码（如 WL-001 完成）进行确认。")
        return InboxEvent.STATUS_APPLIED
    if n < 1 or n > len(choice.candidate_ids):
        _send_dm(event, f"请回复 1 到 {len(choice.candidate_ids)} 之间的编号。")
        return InboxEvent.STATUS_APPLIED
    assignment = (
        Assignment.objects.filter(
            pk=choice.candidate_ids[n - 1], student=student, revoked_at__isnull=True,
            notice__status=Notice.STATUS_ACTIVE
        )
        .select_related("notice", "notice__classroom")
        .first()
    )
    if assignment is None:
        _send_dm(event, "候选列表已失效，请回发事项短码进行确认。")
        return InboxEvent.STATUS_APPLIED
    choice.used_at = now
    choice.save(update_fields=["used_at"])
    return _mark_progress(event, assignment, choice.source_event.text, now)


def _apply_by_candidates(event: InboxEvent, student, text: str, now) -> str:
    """③ 候选检索：零候选给查询说明；单一候选直接确认；多候选创建带班名和短码的列表。"""
    candidates = list(
        Assignment.objects.filter(
            student=student, revoked_at__isnull=True, done_at__isnull=True, notice__status=Notice.STATUS_ACTIVE
        )
        .select_related("notice", "notice__classroom")
        .order_by("notice__created_at")
    )
    if not candidates:
        _send_dm(event, "您当前没有进行中的事项。如需查询请联系班委。")
        return InboxEvent.STATUS_APPLIED
    if len(candidates) == 1:
        return _mark_progress(event, candidates[0], text, now)

    ReplyChoice.objects.filter(bot=event.bot, sender_key=event.sender_key, superseded=False).update(
        superseded=True
    )
    ReplyChoice.objects.create(
        bot=event.bot,
        sender_key=event.sender_key,
        source_event=event,
        candidate_ids=[str(a.id) for a in candidates],
        expires_at=now + timedelta(seconds=settings.REPLY_CHOICE_TTL_SECONDS),
    )
    lines = [f"您有 {len(candidates)} 项进行中的事项，请回复「第 N 项」或直接回发短码："]
    for i, a in enumerate(candidates, 1):
        lines.append(f"{i}. 【{a.notice.classroom.name}｜{a.notice.short_code}】{_current_title(a)}")
    _send_dm(event, "\n".join(lines))
    return InboxEvent.STATUS_APPLIED


def _mark_progress(event: InboxEvent, assignment: Assignment, text: str, now) -> str:
    """进度状态转换：重复回执返回当前结果、不覆盖首次时间（首达优先）。"""
    action = SHORT_CODE_RE.sub("", text).strip(" \t\n，,。.!！")
    is_done = bool(DONE_RE.fullmatch(action))
    is_ack = bool(ACK_RE.fullmatch(action))
    if not is_done and not is_ack:
        _send_dm(
            event,
            f"您的事项 {assignment.notice.short_code} 当前状态：{assignment_status(assignment)}。"
            f"回复「{assignment.notice.short_code} 收到」或「{assignment.notice.short_code} 完成」。",
        )
        return InboxEvent.STATUS_APPLIED

    if is_done:
        if assignment.done_at is None:
            assignment.done_at = now
        if assignment.ack_at is None:
            assignment.ack_at = now
    elif is_ack:
        if assignment.ack_at is None:
            assignment.ack_at = now
    assignment.save(update_fields=["ack_at", "done_at"])

    _send_dm(event, f"已记录：事项 {assignment.notice.short_code} 当前状态：{assignment_status(assignment)}。")
    return InboxEvent.STATUS_APPLIED
