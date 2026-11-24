"""班务助手对话窗口的流程编排：选班、选模板、逐项追问与确认发布。

对话状态由 chat.AssistantDraft 承载，每轮输入与助手回复都记为一条
AssistantTurn；console 入口只调用本模块，不写业务逻辑。字段提取全部
使用规则（时间表达式、地点短语、关键词猜模板），AI 不参与。
"""

import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.db import transaction
from django.utils import timezone

from apps.chat.models import AssistantDraft, AssistantTurn, ChatMessage, DirectMessage
from apps.roster.models import Membership
from apps.roster.permissions import can_publish, managed_class_ids
from apps.workflows.notice_templates import (
    TEMPLATES,
    describe_default,
    due_at_choices,
    field_of,
    guess_template,
    next_missing,
    with_defaults,
)
from apps.workflows.publish_notice import PublishItem, publish_notice

DETAILS_FIELDS = ("location", "materials", "link", "submit_method")

WEEKDAY_NAMES = {"周一": 0, "周二": 1, "周三": 2, "周四": 3, "周五": 4, "周六": 5, "周日": 6, "周天": 6}

TIME_RETRY_MESSAGE = "没看懂这个时间，请写成'11月26日 18:00'或点下面的选项"
PAST_TIME_MESSAGE = "这个时间已经过去了，请重新输入"
CONFIRMING_GUIDE_MESSAGE = "必填项已齐，请在上方确认卡片里发布，或点“修改…”调整某一项。"

_ABS_RE = re.compile(r"(?:(\d{4})年)?(\d{1,2})月(\d{1,2})日\s*(\d{1,2})[:：点](\d{1,2})?分?")
_REL_RE = re.compile(
    r"(今天|今晚|明天|明晚|明日|后天)\s*(凌晨|早上|上午|中午|午后|下午|傍晚|晚上|晚)?\s*(\d{1,2})[:：点](\d{1,2})?分?"
)
_WEEK_RE = re.compile(
    r"(下)?(本|这)?周([一二三四五六日天])\s*(凌晨|早上|上午|中午|午后|下午|傍晚|晚上|晚)?\s*(\d{1,2})[:：点](\d{1,2})?分?"
)
_TIME_ONLY_RE = re.compile(r"(?<![\d年月日周])(\d{1,2})[:：点](\d{1,2})?分?")
_LOCATION_RE = re.compile(
    r"(?:到|在)([^，。,；、\s]{1,24}?)(?=集合|上课|开会|报到|参加|考试|签到|领取|培训|活动|讨论|集合完)"
)
_AFTERNOON_WORDS = ("午后", "下午", "傍晚", "晚上", "晚", "中午")


class FlowError(Exception):
    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(message)


@dataclass
class ConfirmResult:
    notice: object
    sent: int


def _utc(dt: datetime) -> datetime:
    return dt.astimezone(ZoneInfo("UTC"))


def _local(dt: datetime, tz_name: str) -> datetime:
    return dt.astimezone(ZoneInfo(tz_name))


def _iso(dt: datetime) -> str:
    return _utc(dt).isoformat()


def _load_due(slots: dict) -> datetime | None:
    raw = slots.get("due_at")
    if not raw:
        return None
    return datetime.fromisoformat(raw)


def _apply_meridiem(hour: int, word: str | None) -> int:
    if word in _AFTERNOON_WORDS and hour < 12:
        return hour + 12
    return hour


def parse_when(text: str, now: datetime, tz_name: str) -> datetime | None:
    """规则解析中文时间表达式，返回 UTC 时间；解析不出返回 None。"""
    text = text.strip()
    tz = ZoneInfo(tz_name)
    local_now = now.astimezone(tz)

    match = _ABS_RE.search(text)
    if match:
        year, month, day, hour, minute = [int(x or 0) for x in match.groups()]
        try:
            due = datetime(year or local_now.year, month, day, hour, minute, tzinfo=tz)
        except ValueError:
            return None
        return _utc(due)

    match = _REL_RE.search(text)
    if match:
        day_word, meridiem, hour, minute = match.groups()
        hour = _apply_meridiem(int(hour), meridiem)
        if day_word in ("今晚", "明晚") and hour < 12:
            hour += 12
        offset = {"今天": 0, "今晚": 0, "明天": 1, "明晚": 1, "明日": 1, "后天": 2}[day_word]
        due = local_now.replace(hour=hour, minute=int(minute or 0), second=0, microsecond=0) + timedelta(days=offset)
        return _utc(due)

    match = _WEEK_RE.search(text)
    if match:
        next_week, _scope, weekday, meridiem, hour, minute = match.groups()
        hour = _apply_meridiem(int(hour), meridiem)
        target_wd = WEEKDAY_NAMES[f"周{weekday}"]
        days_ahead = (target_wd - local_now.weekday()) % 7
        if days_ahead == 0 and (local_now.hour, local_now.minute) >= (hour, int(minute or 0)):
            days_ahead = 7
        if next_week:
            days_ahead += 7
        due = local_now.replace(hour=hour, minute=int(minute or 0), second=0, microsecond=0) + timedelta(days=days_ahead)
        return _utc(due)

    match = _TIME_ONLY_RE.search(text)
    if match:
        hour, minute = match.groups()
        due = local_now.replace(hour=int(hour), minute=int(minute or 0), second=0, microsecond=0)
        return _utc(due)
    return None


def extract_location(text: str) -> str:
    """提取“到教1-222集合”式地点短语；提不出返回空串。"""
    match = _LOCATION_RE.search(text)
    return match.group(1).strip() if match else ""


def extract_title(text: str) -> str:
    """去掉时间与地点短语后剩余部分作为事项标题。"""
    cleaned = text
    for pattern in (_ABS_RE, _REL_RE, _WEEK_RE):
        cleaned = pattern.sub("", cleaned)
    cleaned = _LOCATION_RE.sub("", cleaned)
    return cleaned.strip(" ，。,；;、")


def _needs(draft: AssistantDraft, field: str) -> bool:
    return draft.template in TEMPLATES and field in {f.key for f in TEMPLATES[draft.template].fields}


def _say(draft: AssistantDraft, role: str, text: str, choices: list | None = None) -> AssistantTurn:
    return AssistantTurn.objects.create(draft=draft, role=role, text=text, choices=choices or [])


def _asking_turn(draft: AssistantDraft, field) -> None:
    choices = []
    if field.key == "due_at":
        choices = [label for label, _ in due_at_choices(timezone.now(), draft.classroom.timezone)]
    draft.asking = field.key
    draft.status = AssistantDraft.STATUS_COLLECTING
    draft.save(update_fields=["asking", "status", "updated_at"])
    _say(draft, AssistantTurn.ROLE_ASSISTANT, field.question, choices)


def start_or_resume(user) -> AssistantDraft:
    """返回该用户进行中的草稿；没有就新建，只管一个班时自动选班。"""
    draft = AssistantDraft.objects.filter(
        user=user, status__in=[AssistantDraft.STATUS_COLLECTING, AssistantDraft.STATUS_CONFIRMING]
    ).first()
    if draft:
        return draft
    classroom = None
    class_ids = managed_class_ids(user)
    if len(class_ids) == 1:
        classroom = _first_classroom(class_ids)
    draft = AssistantDraft.objects.create(user=user, classroom=classroom)
    if classroom is None:
        _say(draft, AssistantTurn.ROLE_ASSISTANT, "你好，我是班务助手。先在右上角选一个班级。")
    else:
        _say(draft, AssistantTurn.ROLE_ASSISTANT, "你好，我是班务助手。点下面的模板或直接说要发什么通知。")
    return draft


def _first_classroom(class_ids):
    from apps.roster.models import Classroom

    return Classroom.objects.filter(pk=next(iter(class_ids))).first()


def choose_class(draft: AssistantDraft, classroom) -> AssistantDraft:
    """选班：校验 can_publish 后写入草稿。"""
    if not can_publish(draft.user, classroom):
        raise FlowError("CHOOSE_CLASS_FORBIDDEN", "你在本班没有发布权限")
    draft.classroom = classroom
    draft.save(update_fields=["classroom", "updated_at"])
    _say(draft, AssistantTurn.ROLE_ASSISTANT, f"已切换到 {classroom.name}。点模板或直接说要发什么通知。")
    return draft


def choose_template(draft: AssistantDraft, key: str, now: datetime | None = None) -> AssistantDraft:
    """设置模板并开始逐项追问；已有的槽位值尽量保留。"""
    if key not in TEMPLATES:
        raise FlowError("UNKNOWN_TEMPLATE", "未知的通知模板")
    now = now or timezone.now()
    draft.template = key
    draft.status = AssistantDraft.STATUS_COLLECTING
    draft.asking = ""
    draft.save(update_fields=["template", "status", "asking", "updated_at"])
    _say(draft, AssistantTurn.ROLE_ASSISTANT, f"好的，按「{TEMPLATES[key].label}」来。")
    _advance(draft, now)
    return draft


def handle_text(draft: AssistantDraft, text: str, now: datetime | None = None) -> AssistantDraft:
    """用户输入文字：先当作当前追问字段的答案，再按规则提取补齐其余缺项。"""
    now = now or timezone.now()
    text = text.strip()
    if not text:
        return draft
    draft = AssistantDraft.objects.get(pk=draft.pk)
    _say(draft, AssistantTurn.ROLE_USER, text)

    if draft.classroom is None:
        _say(draft, AssistantTurn.ROLE_ASSISTANT, "请先选择要在哪个班发通知。")
        return draft

    if not draft.template:
        key = guess_template(text)
        draft.template = key
        draft.save(update_fields=["template", "updated_at"])
        _say(draft, AssistantTurn.ROLE_ASSISTANT, f"看起来是「{TEMPLATES[key].label}」，按这个模板继续。")

    if draft.status == AssistantDraft.STATUS_CONFIRMING:
        _say(draft, AssistantTurn.ROLE_ASSISTANT, CONFIRMING_GUIDE_MESSAGE)
        return draft

    tz = draft.classroom.timezone
    parsed_when = parse_when(text, now, tz)
    location = extract_location(text)
    title_candidate = extract_title(text)
    slots = dict(draft.slots)
    asking = draft.asking

    if asking:
        if asking == "due_at":
            if parsed_when is None:
                _say(draft, AssistantTurn.ROLE_ASSISTANT, TIME_RETRY_MESSAGE,
                     [label for label, _ in due_at_choices(now, tz)])
                return draft
            if parsed_when <= now:
                _say(draft, AssistantTurn.ROLE_ASSISTANT, PAST_TIME_MESSAGE,
                     [label for label, _ in due_at_choices(now, tz)])
                return draft
            slots["due_at"] = _iso(parsed_when)
        elif asking == "title":
            slots["title"] = title_candidate or text
        elif asking == "location":
            slots["location"] = location or text
        else:
            slots[asking] = text
        asking = ""

    if parsed_when is not None and not slots.get("due_at"):
        if parsed_when <= now:
            slots["due_at"] = ""
            draft.slots = slots
            draft.asking = "due_at"
            draft.save(update_fields=["slots", "asking", "updated_at"])
            _say(draft, AssistantTurn.ROLE_ASSISTANT, PAST_TIME_MESSAGE,
                 [label for label, _ in due_at_choices(now, tz)])
            return draft
        slots["due_at"] = _iso(parsed_when)
    if location and _needs(draft, "location") and not slots.get("location"):
        slots["location"] = location
    if title_candidate and not slots.get("title"):
        slots["title"] = title_candidate

    draft.slots = slots
    draft.asking = asking
    draft.status = AssistantDraft.STATUS_COLLECTING
    draft.save(update_fields=["slots", "asking", "status", "updated_at"])
    _advance(draft, now)
    return draft


def edit_field(draft: AssistantDraft, field: str, now: datetime | None = None) -> AssistantDraft:
    """确认卡片上点“修改某项”：回到 collecting，只追问这一项。"""
    now = now or timezone.now()
    if draft.status != AssistantDraft.STATUS_CONFIRMING:
        raise FlowError("NOT_CONFIRMING", "只有待确认的草稿才能修改")
    spec = field_of(draft.template, field)
    _asking_turn(draft, spec)
    return draft


def confirm(draft: AssistantDraft, user) -> ConfirmResult:
    """确认发布：锁草稿的同一事务里复验权限、发布、建群消息、标记已发布。"""
    with transaction.atomic():
        locked = AssistantDraft.objects.select_for_update().get(pk=draft.pk)
        if locked.status == AssistantDraft.STATUS_PUBLISHED:
            return ConfirmResult(locked.notice, _dm_count(locked.notice))
        if locked.status != AssistantDraft.STATUS_CONFIRMING:
            raise FlowError("NOT_CONFIRMING", "必填项还没补齐，暂时不能发布")
        if not can_publish(user, locked.classroom):
            raise FlowError("PUBLISH_FORBIDDEN", "发布人未在本班授权名单")

        slots, _filled = with_defaults(locked.template, locked.slots)
        due = _load_due(slots)
        remind = slots.get("remind_before")
        if remind is not None and due - timedelta(minutes=int(remind)) <= timezone.now():
            remind = None
        details = {key: slots[key] for key in DETAILS_FIELDS if slots.get(key)}

        notice = publish_notice(
            classroom=locked.classroom,
            author=user,
            item=PublishItem(
                title=slots["title"],
                audience_type="class",
                audience_label="",
                due_at=due,
                remind_before_minutes=int(remind) if remind is not None else None,
                evidence=slots["title"],
            ),
            template=locked.template,
            details=details,
        )
        ChatMessage.objects.create(
            classroom=locked.classroom,
            author=user,
            text=f"发布了通知：{slots['title']}",
            notice=notice,
            is_request=False,
            request_id=uuid.uuid4(),
        )
        locked.status = AssistantDraft.STATUS_PUBLISHED
        locked.notice = notice
        locked.asking = ""
        locked.save(update_fields=["status", "notice", "asking", "updated_at"])
        sent = _dm_count(notice)
        _say(locked, AssistantTurn.ROLE_ASSISTANT, f"已发给 {sent} 位同学，并在{locked.classroom.name}群里发了通知。")
        return ConfirmResult(notice, sent)


def discard(draft: AssistantDraft) -> AssistantDraft:
    """放弃草稿：标为 discarded，之后可以开始新草稿。"""
    draft.status = AssistantDraft.STATUS_DISCARDED
    draft.asking = ""
    draft.save(update_fields=["status", "asking", "updated_at"])
    _say(draft, AssistantTurn.ROLE_ASSISTANT, "已放弃本次草稿。")
    return draft


def _dm_count(notice) -> int:
    return DirectMessage.objects.filter(notice=notice, kind="new").count()


def _advance(draft: AssistantDraft, now: datetime) -> None:
    """都齐了就进入确认并给卡片；否则追问下一个缺少的必填项。"""
    field = next_missing(draft.template, draft.slots)
    if field is not None:
        _asking_turn(draft, field)
        return
    due = _load_due(draft.slots)
    if due is not None and due <= now:
        draft.slots["due_at"] = ""
        draft.asking = "due_at"
        draft.save(update_fields=["slots", "asking", "updated_at"])
        _say(draft, AssistantTurn.ROLE_ASSISTANT, PAST_TIME_MESSAGE,
             [label for label, _ in due_at_choices(now, draft.classroom.timezone)])
        return
    draft.status = AssistantDraft.STATUS_CONFIRMING
    draft.asking = ""
    draft.save(update_fields=["status", "asking", "updated_at"])
    _say(draft, AssistantTurn.ROLE_ASSISTANT, confirmation_card(draft))


def confirmation_card(draft: AssistantDraft) -> str:
    """确认卡片文案：班级、对象、事项、时间、地点、材料、链接与默认值提示。"""
    slots, filled = with_defaults(draft.template, draft.slots)
    classroom = draft.classroom
    audience_count = Membership.objects.filter(classroom=classroom, active=True).count()
    lines = [f"班级：{classroom.name}", f"对象：全班 {audience_count} 人", f"事项：{slots['title']}"]
    due = _load_due(slots)
    if due is not None:
        local = _local(due, classroom.timezone)
        lines.append(f"时间：{local.month}月{local.day}日 {local.hour:02d}:{local.minute:02d}")
    labels = {"location": "地点", "materials": "材料", "link": "链接", "submit_method": "提交方式"}
    for key, label in labels.items():
        if slots.get(key):
            lines.append(f"{label}：{slots[key]}")
    remind = slots.get("remind_before")
    if remind is not None:
        lines.append(f"提醒时间：{_remind_text(int(remind))}")
    default_notes = [describe_default(f) for f in filled]
    if default_notes:
        lines.append("已按默认设置：" + "、".join(default_notes))
    lines.append("确认无误请点“确认发布”。")
    return "\n".join(lines)


def _remind_text(minutes: int) -> str:
    if minutes % 1440 == 0:
        return f"截止前 {minutes // 1440} 天"
    if minutes % 60 == 0:
        return f"截止前 {minutes // 60} 小时"
    return f"截止前 {minutes} 分钟"
