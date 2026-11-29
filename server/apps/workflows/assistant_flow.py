"""班务助手对话窗口的流程编排：选班、选模板、逐项追问与确认发布。

对话状态由 chat.AssistantDraft 承载，每轮输入与助手回复都记为一条
AssistantTurn；console 入口只调用本模块，不写业务逻辑。字段提取全部
使用规则（时间表达式、地点短语、关键词猜模板），AI 不参与。
"""

import logging
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.db import transaction
from django.db.models import Count, F, Q
from django.utils import timezone

from apps.chat.models import AssistantDraft, AssistantTurn, ChatMessage
from apps.notices.models import Notice, NoticeRevision
from apps.roster.models import ClassRole, Classroom, Membership, Team, TeamMember
from apps.roster.permissions import can_manage_class, can_publish, can_remind, is_monitor, managed_class_ids
from apps.roster.selectors import active_class_plan, class_teachers, unassigned_members
from apps.roster.teams import create_temp_plan, random_fill
from apps.workflows.assistant_prefs import deep_thinking_enabled
from apps.workflows.class_actions import cancel_notice
from apps.workflows.followups import RemindError, remind_notice
from apps.workflows.notice_format import (
    clip_title,
    grounded_highlights,
    is_long_text,
    normalize_body,
    short_title,
)
from apps.workflows.notice_templates import (
    TEMPLATES,
    due_at_choices,
    duration_text,
    effective_remind,
    field_of,
    guess_template,
    next_missing,
    online_adjusted,
    plausible_location,
    remind_text,
    time_label,
    with_defaults,
)
from apps.workflows.publish_notice import PublishError, PublishItem, publish_notice
from apps.workflows.revise_notice import ReviseError, revise_notice

DETAILS_FIELDS = ("location", "materials", "link", "submit_method", "highlights", "body")
CHAT_EDIT_REPLY = "已按你的意思修改，请核对下面的卡片。"

WEEKDAY_NAMES = {"周一": 0, "周二": 1, "周三": 2, "周四": 3, "周五": 4, "周六": 5, "周日": 6, "周天": 6}

TIME_RETRY_MESSAGE = "没看懂这个时间，请写成'11月26日 18:00'或点下面的选项"
PAST_TIME_MESSAGE = "这个时间已经过去了，请重新输入"
CONFIRMING_GUIDE_MESSAGE = "必填项已齐，请在上方确认卡片里发布，或点“修改…”调整某一项。"
REMIND_RETRY_MESSAGE = "没看懂这个提醒设置，请写成‘2小时’这样的时长，或点下面的选项"

REMIND_CHOICES = ("提前 1 小时", "提前 2 小时", "提前 1 天", "不提醒")
_REMIND_RE = re.compile(r"^(?:提前)?(\d{1,3})(小时|分钟|天)$")

_MERIDIEM = r"(凌晨|早上|上午|中午|午后|下午|傍晚|晚上|晚)"
_MINUTE = r"(半|一刻|三刻|\d{1,2})?分?"
# D-13：紧挨时间的“截止 / 截止前 / 截止到 / 前截止”跟随时间一起去掉
_BEFORE = r"\s*(?:截止前|截止到|截止|之前|以前|前)?\s*(?:截止)?"
_LEADING = r"(?:截止到|截止)?"

_ABS_RE = re.compile(
    r"(?:(\d{4})年)?(\d{1,2})月(\d{1,2})[日号]\s*" + _MERIDIEM + r"?\s*(\d{1,2})[:：点]" + _MINUTE + _BEFORE
)
_REL_RE = re.compile(
    r"(今天|今晚|明天|明晚|明日|后天)\s*" + _MERIDIEM + r"?\s*(\d{1,2})[:：点]" + _MINUTE + _BEFORE
)
_WEEK_RE = re.compile(
    r"(下)?(本|这)?周([一二三四五六日天])\s*" + _MERIDIEM + r"?\s*(\d{1,2})[:：点]" + _MINUTE + _BEFORE
)
_TIME_ONLY_MER_RE = re.compile(_MERIDIEM + r"\s*(\d{1,2})[:：点]" + _MINUTE + _BEFORE)
_TIME_ONLY_RE = re.compile(r"(?<![\u4e00-\u9fa5])(\d{1,2})[:：点]" + _MINUTE + r"\s*" + _BEFORE)
_ABS_DATE_RE = re.compile(_LEADING + r"(?:(\d{4})年)?(\d{1,2})月(\d{1,2})[日号]\s*" + _BEFORE)
_REL_DATE_RE = re.compile(_LEADING + r"(今天|今晚|明天|明晚|明日|后天)" + _BEFORE)
_WEEK_DATE_RE = re.compile(_LEADING + r"(下)?(本|这)?周([一二三四五六日天])" + _BEFORE)
DATE_ONLY_PATTERNS = (_ABS_DATE_RE, _REL_DATE_RE, _WEEK_DATE_RE)
DEFAULT_DATE_HOUR = 18
_LOCATION_RE = re.compile(
    r"(?:到|在)([^，。,；、\s]{1,24}?)(?=集合|上课|开会|报到|参加|考试|签到|领取|培训|活动|讨论|集合完)"
)
_AFTERNOON_WORDS = ("午后", "下午", "傍晚", "晚上", "晚", "中午")
_EVENING_WORDS = ("晚", "晚上", "傍晚", "今晚", "明晚")
_DAY_OFFSETS = {"今天": 0, "今晚": 0, "明天": 1, "明晚": 1, "明日": 1, "后天": 2}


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


def _minute_value(raw: str | None) -> int | None:
    """分钟解析：支持数字、半（30）、一刻（15）、三刻（45）；越界返回 None。"""
    if raw is None or raw == "":
        return 0
    table = {"半": 30, "一刻": 15, "三刻": 45}
    if raw in table:
        return table[raw]
    minute = int(raw)
    return minute if 0 <= minute <= 59 else None


def _adjust_hour(hour: int, meridiem: str | None, evening: bool = False) -> tuple[int, int] | None:
    """统一上下午换算，返回 (小时, 顺延天数)；越界返回 None。

    24 点和晚上 12 点按次日 0 点；“点”后跟 25 点、60 分这类越界值不算时间。
    """
    if hour == 24:
        return 0, 1
    is_evening = evening or meridiem in _EVENING_WORDS
    if hour == 12 and is_evening:
        return 0, 1
    if (meridiem in _AFTERNOON_WORDS or evening) and 0 < hour < 12:
        hour += 12
    if hour > 23:
        return None
    return hour, 0


def parse_when(text: str, now: datetime, tz_name: str) -> datetime | None:
    """规则解析中文时间表达式，返回 UTC 时间；解析不出或越界返回 None。"""
    return parse_when_detail(text, now, tz_name)[0]


def parse_when_detail(text: str, now: datetime, tz_name: str) -> tuple[datetime | None, bool]:
    """规则解析中文时间表达式，返回 (UTC 时间, 是否只写了日期)。

    只写日期、不写几点（“周五之前”“明天交表”）按当天 18:00 处理，
    与快捷选项一致（C-3）；解析不出或越界返回 (None, False)。
    """
    text = text.strip()
    tz = ZoneInfo(tz_name)
    local_now = now.astimezone(tz)

    match = _ABS_RE.search(text)
    if match:
        year, month, day, meridiem, hour, minute_raw = match.groups()
        minute = _minute_value(minute_raw)
        adjusted = _adjust_hour(int(hour), meridiem)
        if minute is None or adjusted is None or not 1 <= int(month) <= 12 or not 1 <= int(day) <= 31:
            return None, False
        hour, extra_days = adjusted
        try:
            due = datetime(int(year or local_now.year), int(month), int(day), hour, minute, tzinfo=tz)
        except ValueError:
            return None, False
        due += timedelta(days=extra_days)
        if year is None and due <= now:
            due = due.replace(year=due.year + 1)
        return _utc(due), False

    match = _REL_RE.search(text)
    if match:
        day_word, meridiem, hour, minute_raw = match.groups()
        minute = _minute_value(minute_raw)
        adjusted = _adjust_hour(int(hour), meridiem, evening=day_word in ("今晚", "明晚"))
        if minute is None or adjusted is None:
            return None, False
        hour, extra_days = adjusted
        offset = _DAY_OFFSETS[day_word] + extra_days
        due = local_now.replace(hour=hour, minute=minute, second=0, microsecond=0) + timedelta(days=offset)
        return _utc(due), False

    match = _WEEK_RE.search(text)
    if match:
        next_week, scope, weekday, meridiem, hour, minute_raw = match.groups()
        minute = _minute_value(minute_raw)
        adjusted = _adjust_hour(int(hour), meridiem)
        if minute is None or adjusted is None:
            return None, False
        hour, extra_days = adjusted
        target_wd = WEEKDAY_NAMES[f"周{weekday}"]
        if next_week:
            days_ahead = (7 - local_now.weekday()) + target_wd
        elif scope:
            # 带“本/这”的星期指本周：已过（含跨到昨天）就返回过去时间，交上层按“已经过去”处理
            days_ahead = target_wd - local_now.weekday()
        else:
            days_ahead = (target_wd - local_now.weekday()) % 7
            if days_ahead == 0 and (local_now.hour, local_now.minute) >= (hour, minute):
                days_ahead = 7
        days_ahead += extra_days
        due = local_now.replace(hour=hour, minute=minute, second=0, microsecond=0) + timedelta(days=days_ahead)
        return _utc(due), False

    match = _TIME_ONLY_MER_RE.search(text)
    if match:
        meridiem, hour, minute_raw = match.groups()
        hour, minute_raw, meridiem = int(hour), minute_raw, meridiem
    else:
        match = _TIME_ONLY_RE.search(text)
        if not match:
            return _date_only(text, local_now, now)
        hour, minute_raw, meridiem = int(match.group(1)), match.group(2), None
    minute = _minute_value(minute_raw)
    adjusted = _adjust_hour(hour, meridiem)
    if minute is None or adjusted is None:
        return None, False
    hour, extra_days = adjusted
    due = local_now.replace(hour=hour, minute=minute, second=0, microsecond=0) + timedelta(days=extra_days)
    if due <= local_now:
        due += timedelta(days=1)
    return _utc(due), False


def _date_only(text: str, local_now: datetime, now: datetime) -> tuple[datetime | None, bool]:
    """只写日期不写几点的分支：按当天 18:00 处理（C-3）。"""
    match = _ABS_DATE_RE.search(text)
    if match:
        year, month, day = match.groups()
        if not 1 <= int(month) <= 12 or not 1 <= int(day) <= 31:
            return None, False
        try:
            due = datetime(int(year or local_now.year), int(month), int(day),
                           DEFAULT_DATE_HOUR, 0, tzinfo=local_now.tzinfo)
        except ValueError:
            return None, False
        if year is None and due <= now:
            due = due.replace(year=due.year + 1)
        return _utc(due), True

    match = _REL_DATE_RE.search(text)
    if match:
        offset = _DAY_OFFSETS[match.group(1)]
        due = local_now.replace(hour=DEFAULT_DATE_HOUR, minute=0, second=0, microsecond=0) + timedelta(days=offset)
        return _utc(due), True

    match = _WEEK_DATE_RE.search(text)
    if match:
        next_week, scope, weekday = match.groups()
        target_wd = WEEKDAY_NAMES[f"周{weekday}"]
        if next_week:
            days_ahead = (7 - local_now.weekday()) + target_wd
        elif scope:
            days_ahead = target_wd - local_now.weekday()
        else:
            days_ahead = (target_wd - local_now.weekday()) % 7
            if days_ahead == 0 and (local_now.hour, local_now.minute) >= (DEFAULT_DATE_HOUR, 0):
                days_ahead = 7
        due = local_now.replace(hour=DEFAULT_DATE_HOUR, minute=0, second=0, microsecond=0) + timedelta(days=days_ahead)
        return _utc(due), True
    return None, False


_PLACE_LABEL_RE = re.compile(r"(?:地点|地址|考场|集合地点|活动地点)\s*[:：]\s*([^\s，,。；;]{1,20})")


def _place_in_text(text: str) -> bool:
    """原文里有没有实际地点：“到X集合”式或“地点：X”式（第 17 批，判断是否线上任务用）。"""
    if extract_location(text):
        return True
    match = _PLACE_LABEL_RE.search(text)
    return bool(match and plausible_location(match.group(1)))


def extract_location(text: str) -> str:
    """提取“到教1-222集合”式地点短语；提不出或不像实际地点（第 17 批）时返回空串。"""
    match = _LOCATION_RE.search(text)
    value = match.group(1).strip() if match else ""
    return value if plausible_location(value) else ""


def extract_title(text: str) -> str:
    """去掉时间与地点短语后剩余部分作为事项标题。

    “X点前”的“前/之前/以前”已并入时间正则一起去掉（C-2），
    事项开头的字（如“前台”）不动；只写日期的部分也一并去掉（C-3）。
    """
    cleaned = text
    for pattern in (_ABS_RE, _REL_RE, _WEEK_RE, _TIME_ONLY_MER_RE, _TIME_ONLY_RE, *DATE_ONLY_PATTERNS):
        cleaned = pattern.sub("", cleaned)
    cleaned = _LOCATION_RE.sub("", cleaned)
    return cleaned.strip(" ，。,；;、")


def _needs(draft: AssistantDraft, field: str) -> bool:
    return draft.template in TEMPLATES and field in {f.key for f in TEMPLATES[draft.template].fields}


NO_TEACHER_MESSAGE = "本班还没有老师，请联系管理员"
ON_BEHALF_QUESTION = "代哪位老师发布？"
ON_BEHALF_RETRY_MESSAGE = "没有找到这位老师，请点下面的选项选择本班老师"
ON_BEHALF_MISSING_MESSAGE = "请先选择代哪位老师发布"


def _display_name(user) -> str:
    return (user.get_full_name() or user.username).strip()


def _teacher_choice_label(user, teachers) -> str:
    """代发选项显示文字：出现同名老师时用“姓名（用户名）”区分（D-4）。"""
    name = _display_name(user)
    same_name = [t for t in teachers if _display_name(t) == name]
    if len(same_name) > 1:
        return f"{name}（{user.username}）"
    return name


def _teacher_by_label(classroom, label: str):
    """按选项显示文字找回本班老师；找不到返回 None（防伪造）。"""
    teachers = class_teachers(classroom)
    for teacher in teachers:
        if _teacher_choice_label(teacher, teachers) == label.strip():
            return teacher
    return None


def _teacher_by_pk(classroom, pk: str):
    try:
        return ClassRole.objects.select_related("web_user").get(
            classroom=classroom, role=ClassRole.ROLE_TEACHER, web_user_id=pk
        ).web_user
    except (ClassRole.DoesNotExist, ValueError, TypeError):
        return None


def _is_monitor_publisher(user, classroom) -> bool:
    """学委代发判定（D-1）：管理员不走代发，权限判断用 permissions.is_monitor。"""
    if user.is_superuser:
        return False
    return is_monitor(user, classroom)


def can_change_on_behalf(draft: AssistantDraft) -> bool:
    """确认卡片能否修改发布身份（D-3）：学委且本班老师多于 1 位。

    只读判定，供视图 _page/_editable_field 与 edit_field 三处共用，
    保证“显示按钮”与“允许修改”判定同源。
    """
    return (
        draft.status == AssistantDraft.STATUS_CONFIRMING
        and _is_monitor_publisher(draft.user, draft.classroom)
        and len(class_teachers(draft.classroom)) > 1
    )


AUDIENCE_QUESTION = "发给谁？"
AUDIENCE_RETRY_MESSAGE = "请点下面的选项选择发送对象"


def can_change_audience(draft: AssistantDraft) -> bool:
    """确认卡片能否修改发送对象（6A REQ-C-01）：本班有 active 长期小组方案。

    只读判定，供视图 _page/_editable_field 与 edit_field 共用，
    保证“显示按钮”与“允许修改”判定同源。
    """
    return (
        draft.status == AssistantDraft.STATUS_CONFIRMING
        and active_class_plan(draft.classroom) is not None
    )


def _audience_choices(draft: AssistantDraft) -> list:
    """发送对象快捷选项：全班 + 当前方案的各小组名。

    方案已结束（confirm 复验被拦后退回追问）时只剩“全班”可选。
    """
    plan = active_class_plan(draft.classroom)
    if plan is None:
        return ["全班"]
    return ["全班"] + [team.name for team in Team.objects.filter(plan=plan).order_by("sort", "pk")]


TEAM_SETUP_QUESTION = "要组队吗？"
TEAM_MODE_QUESTION = "怎么分组？"
TEAM_SIZE_QUESTION = "每组几人？"
TEAM_DEADLINE_QUESTION = "组队截止时间？"
TEAM_SETUP_RETRY_MESSAGE = "请点下面的选项选择是否组队"
TEAM_MODE_RETRY_MESSAGE = "请点下面的选项选择分组方式"
TEAM_SIZE_RETRY_MESSAGE = "每组人数请写 2 至 10 人，或点下面的选项"
TEAM_DEADLINE_RETRY_MESSAGE = "组队截止时间要早于通知的截止时间，请重新选择"
TEAM_MODE_CHOICES = ("学生自选", "系统随机")
TEAM_SIZE_CHOICES = ("2 人", "3 人", "4 人", "5 人")
_TEAM_SIZE_RE = re.compile(r"^(\d{1,2})\s*人?$")


def can_change_team_setup(draft: AssistantDraft) -> bool:
    """确认卡片能否设置组队（6B REQ-E-01）：各模板都有，只看是否待确认。

    只读判定，供视图 _page/_editable_field 与 edit_field 三处共用，
    保证“显示按钮”与“允许修改”判定同源。
    """
    return draft.status == AssistantDraft.STATUS_CONFIRMING


def _team_setup_choices(draft: AssistantDraft) -> list:
    """组队选项：不组队（默认）+ 临时组队；本班有 active 长期方案才有“用长期小组”。

    F-3：发送对象是某个小组时不出现“临时组队”——临时方案按全班人数
    建组，会把没收到通知的同学也分进去。
    """
    choices = ["不组队"]
    if active_class_plan(draft.classroom) is not None:
        choices.append("用长期小组")
    audience = draft.slots.get("audience")
    if not audience or audience == "class":
        choices.append("临时组队")
    return choices


def _parse_team_size(text: str) -> int | None:
    """解析“4 人 / 4人 / 4”，范围 2～10；越界或解析不出返回 None。"""
    match = _TEAM_SIZE_RE.match(text.strip())
    if not match:
        return None
    size = int(match.group(1))
    return size if 2 <= size <= 10 else None


def _team_setup_line(slots: dict, classroom) -> str:
    """确认卡片的组队行（6B REQ-E-04）；不组队返回空串。

    F-3：发送对象是某个小组时不显示临时组队行——confirm 会拦下并退回
    重新设置组队，卡片不再预告这个无效组合。
    """
    setup = slots.get("team_setup") or "none"
    if setup == "none":
        return ""
    if setup == "long_term":
        plan = active_class_plan(classroom)
        if plan is None:
            return ""
        return f"组队：用长期小组「{plan.title}」"
    audience = slots.get("audience")
    if audience and audience != "class":
        return ""
    mode_text = "学生自选" if slots.get("team_mode") == "self" else "系统随机"
    line = f"组队：临时组队，{mode_text}，每组 {slots.get('team_size')} 人"
    raw_deadline = slots.get("team_deadline")
    if raw_deadline:
        local = _local(datetime.fromisoformat(raw_deadline), classroom.timezone)
        line += f"，{local.month}月{local.day}日 {local.hour:02d}:{local.minute:02d} 前选好"
    return line


def _ensure_on_behalf(draft: AssistantDraft, slots: dict) -> bool:
    """学委代发前置：确定代哪位老师；返回是否可以继续收集字段。

    老师/管理员直接放行；学委则按本班老师人数自动选中、追问或禁止。
    """
    if not _is_monitor_publisher(draft.user, draft.classroom):
        return True
    if slots.get("on_behalf_of"):
        return True
    teachers = class_teachers(draft.classroom)
    if not teachers:
        _say(draft, AssistantTurn.ROLE_ASSISTANT, NO_TEACHER_MESSAGE)
        return False
    if len(teachers) == 1:
        slots["on_behalf_of"] = str(teachers[0].pk)
        draft.slots = slots
        draft.save(update_fields=["slots", "updated_at"])
        return True
    _asking_turn(draft, _ON_BEHALF_FIELD)
    return False


class _OnBehalfField:
    key = "on_behalf_of"
    question = ON_BEHALF_QUESTION


_ON_BEHALF_FIELD = _OnBehalfField()


class _AudienceField:
    key = "audience"
    question = AUDIENCE_QUESTION


_AUDIENCE_FIELD = _AudienceField()


class _TeamSetupField:
    key = "team_setup"
    question = TEAM_SETUP_QUESTION


_TEAM_SETUP_FIELD = _TeamSetupField()


class _TeamModeField:
    key = "team_mode"
    question = TEAM_MODE_QUESTION


_TEAM_MODE_FIELD = _TeamModeField()


class _TeamSizeField:
    key = "team_size"
    question = TEAM_SIZE_QUESTION


_TEAM_SIZE_FIELD = _TeamSizeField()


class _TeamDeadlineField:
    key = "team_deadline"
    question = TEAM_DEADLINE_QUESTION


_TEAM_DEADLINE_FIELD = _TeamDeadlineField()


def _say(draft: AssistantDraft, role: str, text: str, choices: list | None = None,
         kind: str = "") -> AssistantTurn:
    """记一条对话消息；带快捷选项的消息默认 kind=ask，页面据此显示按钮。"""
    if not kind:
        kind = AssistantTurn.KIND_ASK if choices else AssistantTurn.KIND_REPLY
    return AssistantTurn.objects.create(
        draft=draft, role=role, text=text, choices=choices or [], kind=kind
    )


def _asking_turn(draft: AssistantDraft, field) -> None:
    choices = []
    if field.key == "due_at":
        choices = [label for label, _ in due_at_choices(timezone.now(), draft.classroom.timezone)]
    elif field.key == "remind_before":
        choices = list(REMIND_CHOICES)
    elif field.key == "on_behalf_of":
        teachers = class_teachers(draft.classroom)
        choices = [_teacher_choice_label(t, teachers) for t in teachers]
    elif field.key == "audience":
        choices = _audience_choices(draft)
    elif field.key == "team_setup":
        choices = _team_setup_choices(draft)
    elif field.key == "team_mode":
        choices = list(TEAM_MODE_CHOICES)
    elif field.key == "team_size":
        choices = list(TEAM_SIZE_CHOICES)
    elif field.key == "team_deadline":
        choices = [label for label, _ in due_at_choices(timezone.now(), draft.classroom.timezone)]
    draft.asking = field.key
    draft.status = AssistantDraft.STATUS_COLLECTING
    draft.save(update_fields=["asking", "status", "updated_at"])
    _say(draft, AssistantTurn.ROLE_ASSISTANT, field.question, choices, kind=AssistantTurn.KIND_ASK)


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
    if draft.intent == "followup":
        raise FlowError("FOLLOWUP_OPEN", "请先确认或放弃当前跟进操作")
    draft.template = key
    draft.status = AssistantDraft.STATUS_COLLECTING
    draft.asking = ""
    draft.save(update_fields=["template", "status", "asking", "updated_at"])
    _say(draft, AssistantTurn.ROLE_ASSISTANT, f"好的，按「{TEMPLATES[key].label}」来。")
    _advance(draft, now)
    return draft


STALE_CHOICE_MESSAGE = "这个选项已过期，请看最下面的问题"


def choice_target(user) -> AssistantDraft:
    """快捷选项要交给哪份草稿（页面层统一从这里取，不要直接用 start_or_resume）。

    有进行中的草稿就用它；没有时，如果最近一份草稿刚发布完、队列里还有
    事项（多事项逐件发布），“继续下一项/不用了”挂在它的发布结果上，要交给
    这份已发布的草稿；都不是才新建（start_or_resume）。
    """
    open_draft = AssistantDraft.objects.filter(
        user=user, status__in=[AssistantDraft.STATUS_COLLECTING, AssistantDraft.STATUS_CONFIRMING]
    ).first()
    if open_draft is not None:
        return open_draft
    latest = AssistantDraft.objects.filter(user=user).order_by("-pk").first()
    if latest is not None and latest.status == AssistantDraft.STATUS_PUBLISHED and latest.queue:
        return latest
    return start_or_resume(user)


def answer_choice(draft: AssistantDraft, value: str, now: datetime | None = None) -> AssistantDraft:
    """处理快捷选项点击：value 必须是当前追问那条消息的选项之一。

    旧消息下的选项或草稿不在追问时一律拒绝，不写入 slots（C-1）。
    多事项发布后的“继续下一项/不用了”挂在发布结果消息上（REQ-D-03）。
    """
    now = now or timezone.now()
    value = value.strip()
    draft = AssistantDraft.objects.get(pk=draft.pk)
    if draft.status == AssistantDraft.STATUS_PUBLISHED and draft.queue:
        published_turn = draft.turns.filter(
            role=AssistantTurn.ROLE_ASSISTANT, kind=AssistantTurn.KIND_PUBLISHED
        ).last()
        if published_turn is not None and value in (published_turn.choices or []):
            _say(draft, AssistantTurn.ROLE_USER, value)
            if value == "继续下一项":
                return _start_next_queue_item(draft, now)
            draft.queue = []
            draft.save(update_fields=["queue", "updated_at"])
            _say(draft, AssistantTurn.ROLE_ASSISTANT, "好的，剩下的不发了。")
            return draft
    current_ask = draft.turns.filter(
        role=AssistantTurn.ROLE_ASSISTANT, kind=AssistantTurn.KIND_ASK
    ).last()
    if not draft.asking or current_ask is None or value not in (current_ask.choices or []):
        _say(draft, AssistantTurn.ROLE_USER, value)
        _say(draft, AssistantTurn.ROLE_ASSISTANT, STALE_CHOICE_MESSAGE)
        return draft
    if draft.asking == "followup_switch":
        pending = draft.slots["pending_followup"]
        if value == "放弃草稿并继续":
            discard(draft)
            return handle_text(start_or_resume(draft.user), pending["text"], now)
        slots = dict(draft.slots)
        slots.pop("pending_followup")
        draft.slots = slots
        draft.asking = pending["asking"]
        draft.status = pending["status"]
        draft.save(update_fields=["slots", "asking", "status", "updated_at"])
        _say(draft, AssistantTurn.ROLE_ASSISTANT, "好的，保留当前草稿。")
        if draft.status == AssistantDraft.STATUS_COLLECTING:
            _advance(draft, now)
        return draft
    return handle_text(draft, value, now)


def _keep_extracted(draft: AssistantDraft, slots: dict, title_candidate: str, location: str) -> None:
    """过去时间分支返回前，先把已提取到的事项、地点写进 slots（B-3）。"""
    if title_candidate and not slots.get("title"):
        slots["title"] = title_candidate
    if location and _needs(draft, "location") and not slots.get("location"):
        slots["location"] = location


MAX_QUEUE_ITEMS = 5
TOO_MANY_ITEMS_MESSAGE = f"一次最多 {MAX_QUEUE_ITEMS} 项，其余请分开发"
QUEUE_NEXT_CHOICES = ("继续下一项", "不用了")

logger = logging.getLogger(__name__)


class AiPrefetch(list):
    """prefetch_ai 的结果（第 15 批）。

    列表本身是 AI 识别出的事项，和旧接口一样可以直接比较、遍历；
    另带 reply（班务对话的回复）和 edits（对待确认草稿的修改）。
    """

    def __init__(self, items=(), reply: str = "", edits: dict | None = None):
        super().__init__(items)
        self.reply = reply
        self.edits = edits or {}


RECENT_NOTICE_LIMIT = 5


def _recent_notices(classroom, now: datetime) -> list[dict]:
    """本班最近几条进行中的通知概况，供模型回答“完成得怎么样”：只有统计数字，没有学生姓名。"""
    notices = (
        Notice.objects.filter(classroom=classroom, status=Notice.STATUS_ACTIVE)
        .annotate(
            total=Count("assignment", filter=Q(assignment__revoked_at__isnull=True)),
            done=Count("assignment", filter=Q(assignment__revoked_at__isnull=True,
                                              assignment__done_at__isnull=False)),
        )
        .order_by("-created_at")[:RECENT_NOTICE_LIMIT]
    )
    notices = list(notices)
    revisions = {
        r.notice_id: r for r in NoticeRevision.objects.filter(
            notice__in=notices, revision=F("notice__current_revision"))
    }
    rows = []
    for notice in notices:
        revision = revisions.get(notice.pk)
        if revision is None:
            continue
        due = ""
        if revision.due_at is not None:
            local = _local(revision.due_at, classroom.timezone)
            due = f"{time_label(notice.template)} {local.month}月{local.day}日 {local.hour:02d}:{local.minute:02d}"
        rows.append({
            "code": notice.short_code,
            "title": revision.title[:40],
            "time": due,
            "done": notice.done,
            "total": notice.total,
        })
    return rows


def _known_groups(classroom) -> list[str]:
    plan = active_class_plan(classroom)
    if plan is None:
        return []
    return list(Team.objects.filter(plan=plan).order_by("name").values_list("name", flat=True))


def _chat_history(draft: AssistantDraft) -> list[dict]:
    turns = list(draft.turns.order_by("-id")[:6])
    return [{"role": t.role, "text": t.text[:300]} for t in reversed(turns)]


TITLE_EDIT_WORDS = ("标题", "事项", "名称", "名字", "叫")


def _clean_edits(edits, text: str, now: datetime, tz_name: str) -> dict:
    """只采用合理的修改：时间必须在将来；地点、链接等必须是老师原话里的字；
    标题只有老师提到标题（或新标题就在原话里）时才改。
    模型给的时间没带时区时按班级时区理解，避免和带时区的 now 比较时报错。
    """
    if edits is None:
        return {}
    clean: dict = {}
    title = (edits.title or "").strip()
    if title and (title in text or any(word in text for word in TITLE_EDIT_WORDS)):
        clean["title"] = title[:30]
    due = edits.due_at
    if due is not None and due.tzinfo is None:
        due = due.replace(tzinfo=ZoneInfo(tz_name))
    if due is not None and due > now:
        clean["due_at"] = due
    if edits.remind_before_minutes is not None:
        clean["remind_before"] = edits.remind_before_minutes
    for attr, key in (("location", "location"), ("materials", "materials"),
                      ("link", "link"), ("submission_method", "submit_method")):
        value = (getattr(edits, attr) or "").strip()
        if value and value in text:
            clean[key] = value
    return clean


def _prefetch_chat(draft: AssistantDraft, text: str, now: datetime) -> list:
    """待确认时的一句话：交给模型当作班务对话，可能带回草稿修改。"""
    try:
        from apps.interpretation.providers.http_model import get_provider
        from apps.interpretation.schemas import ChatRequest

        card = draft.turns.filter(role=AssistantTurn.ROLE_ASSISTANT, kind=AssistantTurn.KIND_CARD).last()
        request = ChatRequest(
            text=text, sent_at=now, timezone=draft.classroom.timezone,
            draft_card=card.text if card else "",
            history=_chat_history(draft),
            recent_notices=_recent_notices(draft.classroom, now),
        )
        result = get_provider().chat(request)
        if result is None:
            return []
        edits = _clean_edits(result.edits, text, now, draft.classroom.timezone)
    except Exception as exc:
        logger.warning("AI 对话失败 classroom=%s error=%s", draft.classroom_id, type(exc).__name__)
        return []
    return AiPrefetch(reply=result.reply.strip(), edits=edits)


def prefetch_ai(user, text: str, now: datetime | None = None) -> list[dict]:
    """AI 预取：一句新通知的全部事项，或班务对话的回复；不可用时返回空列表。

    D-7：只读不写、不发数据库写事务，由视图在 transaction.atomic() 之外
    调用，结果传给 handle_text；handle_text 及其调用链不再发网络请求。
    D-8：失败记 logger.warning（班级 id 与异常类型，不记原文），仍静默
    退回规则提取。
    D-16：没有进行中草稿时按 start_or_resume 的规则只读推断班级——
    只管一个班就用这个班的时区调用；管多个班不调用（之后本来就要先选班）。
    第 10 批：用户关闭深度思考开关时直接返回空列表（零网络请求）。
    第 15 批：草稿待确认时把这句话当作班务对话（回答问题或修改草稿）；
    新的一句话不是通知时，模型返回 chat 意图，结果只带 reply。
    """
    if not deep_thinking_enabled(user):
        return []
    now = now or timezone.now()
    text = text.strip()
    if not text or _followup_command(text):
        return []
    draft = AssistantDraft.objects.filter(
        user=user, status__in=[AssistantDraft.STATUS_COLLECTING, AssistantDraft.STATUS_CONFIRMING],
    ).select_related("classroom").first()
    if draft is not None:
        if draft.classroom is None or draft.asking:
            return []
        if draft.status == AssistantDraft.STATUS_CONFIRMING:
            if draft.intent != "publish":
                return []
            return _prefetch_chat(draft, text, now)
        if draft.template:
            return []
        classroom = draft.classroom
    else:
        class_ids = managed_class_ids(user)
        if len(class_ids) != 1:
            return []
        classroom = _first_classroom(class_ids)
        if classroom is None:
            return []
    try:
        from apps.interpretation.providers.http_model import get_provider
        from apps.interpretation.schemas import ExtractRequest

        request = ExtractRequest(
            text=text, sent_at=now, timezone=classroom.timezone,
            known_groups=_known_groups(classroom),
            recent_notices=_recent_notices(classroom, now),
        )
        result = get_provider().extract(request)
    except Exception as exc:
        logger.warning("AI 提取失败 classroom=%s error=%s", classroom.pk, type(exc).__name__)
        return []
    if result.intent in ("chat", "query") and (result.reply or "").strip():
        return AiPrefetch(reply=result.reply.strip())
    if result.intent != "publish" or not result.items:
        return []
    items = []
    for item in result.items:
        # D-11：逐项校验证据与地点是否出现在原文里，不合格的项丢掉；
        # 时间已过去的项保留（由合并层/追问处理）；提醒来不及的丢提醒留项。
        if not item.evidence or item.evidence not in text:
            continue
        if item.location and item.location not in text:
            continue
        location = item.location if plausible_location(item.location) else None
        remind = item.remind_before_minutes
        if remind is not None and item.due_at is not None:
            if (item.due_at - timedelta(minutes=remind)) <= now:
                remind = None
        items.append({
            "title": item.title[:30] if item.title else item.title,
            "due_at": item.due_at,
            "remind_before": remind,
            "submit_method": item.submission_method,
            "location": location,
            "template": item.template if item.template in TEMPLATES else None,
            "materials": item.materials or None,
            "link": item.link if item.link and item.link in text else None,
            "audience": item.audience_label if item.audience_type == "group" and item.audience_label else None,
            "highlights": grounded_highlights(
                item.highlights, text,
                exclude=tuple(v for v in (item.location, item.link) if v),
            ) or None,
        })
    return AiPrefetch(items)


def _queue_entry(item: dict) -> dict:
    """把 AI 提取的一项转成可存进 queue（JSON）的字典。"""
    entry = dict(item)
    due = entry.get("due_at")
    if due is not None and not isinstance(due, str):
        entry["due_at"] = _iso(due)
    return {key: value for key, value in entry.items() if value is not None}


def _merge_one_ai_item(draft: AssistantDraft, slots: dict, ai_item: dict, now: datetime) -> bool:
    """规则字段优先，AI 只补规则没提取到的（REQ-C-03）；AI 的过去时间不采用。"""
    used = False
    if not slots.get("title") and ai_item.get("title"):
        slots["title"] = ai_item["title"]
        used = True
    ai_due = ai_item.get("due_at")
    if isinstance(ai_due, str):
        ai_due = datetime.fromisoformat(ai_due)
    if not slots.get("due_at") and ai_due is not None and ai_due > now:
        slots["due_at"] = _iso(ai_due)
        used = True
    if slots.get("remind_before") in (None, "") and ai_item.get("remind_before") is not None:
        slots["remind_before"] = ai_item["remind_before"]
        used = True
    if not slots.get("submit_method") and ai_item.get("submit_method"):
        slots["submit_method"] = ai_item["submit_method"]
        used = True
    if not slots.get("location") and ai_item.get("location"):
        slots["location"] = ai_item["location"]
        used = True
    return _merge_extra_fields(slots, ai_item) or used


def _merge_extra_fields(slots: dict, ai_item: dict) -> bool:
    """第 15 批：AI 识别的材料、链接和发送小组，规则不会提取这些，缺什么补什么。"""
    used = False
    for key in ("materials", "link", "audience", "highlights"):
        if not slots.get(key) and ai_item.get(key):
            slots[key] = ai_item[key]
            used = True
    return used


def _merge_ai_fields(draft: AssistantDraft, slots: dict, ai_items: list[dict], now: datetime,
                     is_new_input: bool) -> None:
    """合并 AI 预取结果与规则提取（REQ-C-03 / D-10）。

    ai_items 由视图在事务外用 prefetch_ai 预取（D-7），此处不发网络
    请求。单项时规则字段优先、AI 只补缺；AI 返回 2 个以上事项时启用
    队列（REQ-D-01），所有项的事项、时间、地点以 AI 为准，规则提取的
    结果不再合并进去（D-10）：AI 某项缺字段照常追问。
    """
    if not is_new_input or not ai_items:
        return
    if len(ai_items) > 1:
        slots["title"] = ai_items[0].get("title") or slots.get("title") or ""
        ai_due = ai_items[0].get("due_at")
        if isinstance(ai_due, str):
            ai_due = datetime.fromisoformat(ai_due)
        if ai_due is not None and ai_due > now:
            slots["due_at"] = _iso(ai_due)
        elif ai_due is not None:
            slots["due_at"] = ""
        ai_location = ai_items[0].get("location")
        if ai_location:
            slots["location"] = ai_location
        if ai_items[0].get("remind_before") is not None:
            slots["remind_before"] = ai_items[0]["remind_before"]
        if ai_items[0].get("submit_method"):
            slots["submit_method"] = ai_items[0]["submit_method"]
        _merge_extra_fields(slots, ai_items[0])
        draft.queue = [_queue_entry(item) for item in ai_items[1:MAX_QUEUE_ITEMS]]
        slots["queue_total"] = len(ai_items)
        slots["queue_index"] = 1
        slots["ai_used"] = True
        if len(ai_items) > MAX_QUEUE_ITEMS:
            _say(draft, AssistantTurn.ROLE_ASSISTANT, TOO_MANY_ITEMS_MESSAGE)
        return
    used = _merge_one_ai_item(draft, slots, ai_items[0], now)
    if used:
        slots["ai_used"] = True


def _start_next_queue_item(draft: AssistantDraft, now: datetime) -> AssistantDraft:
    """用 queue 里的下一项开一份新草稿，从该项提取到的字段开始（REQ-D-04）。

    D-9：每项按自己的事项标题用 guess_template 判断模板，不沿用上一项。
    D-12：队列开出的草稿统一设 ai_used=True。
    """
    queue = [entry for entry in (draft.queue or [])]
    if not queue:
        return draft
    entry = queue[0]
    old = draft
    old.queue = []
    old.asking = ""
    old.save(update_fields=["queue", "asking", "updated_at"])

    slots = {}
    for key in ("title", "remind_before", "submit_method", "location", "materials", "link", "audience",
                "highlights"):
        if entry.get(key) is not None:
            slots[key] = entry[key]
    if old.slots.get("body"):
        slots["body"] = old.slots["body"]
    due_raw = entry.get("due_at")
    if due_raw:
        due = datetime.fromisoformat(due_raw)
        if due > now:
            slots["due_at"] = _iso(due)
        else:
            slots["due_at"] = ""
    if old.slots.get("on_behalf_of"):
        slots["on_behalf_of"] = old.slots["on_behalf_of"]

    total = old.slots.get("queue_total") or len(queue) + 1
    index = int(old.slots.get("queue_index") or 1) + 1
    slots["queue_total"] = total
    slots["queue_index"] = index
    slots["ai_used"] = True

    template = entry.get("template")
    if template not in TEMPLATES:
        template = guess_template(entry.get("title") or "")
    template = online_adjusted(template, " ".join(str(v) for v in entry.values()), bool(entry.get("location")))
    new_draft = AssistantDraft.objects.create(
        user=old.user, classroom=old.classroom, template=template,
        slots=slots, queue=queue[1:],
    )
    _say(new_draft, AssistantTurn.ROLE_ASSISTANT, f"接下来是第 {index}/{total} 项。")
    _advance(new_draft, now)
    return new_draft


def _apply_chat_edits(draft: AssistantDraft, edits: dict) -> None:
    """把对话里确定的修改写进草稿（字段已由 _clean_edits 校验）。"""
    slots = dict(draft.slots)
    for key, value in edits.items():
        if key == "due_at":
            slots["due_at"] = _iso(value)
            slots["date_only"] = False
        else:
            slots[key] = value
    slots["ai_used"] = True
    draft.slots = slots
    draft.save(update_fields=["slots", "updated_at"])


def handle_text(draft: AssistantDraft, text: str, now: datetime | None = None,
                ai_items: list[dict] | None = None) -> AssistantDraft:
    """用户输入文字：先当作当前追问字段的答案，再按规则提取补齐其余缺项。

    一句新的通知（未选模板且不在追问中）会先走规则提取，再用 AI 补
    规则没提取到的字段（5B REQ-C-03）；AI 结果由视图在事务外用
    prefetch_ai 预取后经 ai_items 传入（D-7），本函数不发网络请求。
    """
    now = now or timezone.now()
    text = text.strip()
    if not text:
        return draft
    draft = AssistantDraft.objects.get(pk=draft.pk)
    _say(draft, AssistantTurn.ROLE_USER, text)

    if draft.asking == "followup_switch":
        _say(draft, AssistantTurn.ROLE_ASSISTANT, "请先点选放弃草稿并继续或先不处理。")
        return draft
    if _handle_followup(draft, text, now):
        return draft

    if draft.classroom is None:
        _say(draft, AssistantTurn.ROLE_ASSISTANT, "请先选择要在哪个班发通知。")
        return draft

    is_new_input = not draft.template and not draft.asking
    ai_reply = getattr(ai_items, "reply", "")
    ai_edits = getattr(ai_items, "edits", {})
    if is_new_input and ai_reply and not ai_items:
        # 第 15 批：深度思考开启时，不是通知的话由 AI 正常回复，不当成通知
        _say(draft, AssistantTurn.ROLE_ASSISTANT, ai_reply)
        return draft
    long_input = is_new_input and is_long_text(text)
    if not draft.template:
        # D-9：多事项时第 1 项按 AI 事项标题猜模板；单项/无 AI 按整句猜
        # 第 15 批：AI 给出了通知类型就直接用
        multi_first_title = ""
        if ai_items and len(ai_items) > 1 and ai_items[0].get("title"):
            multi_first_title = ai_items[0]["title"]
        ai_template = ai_items[0].get("template") if ai_items else None
        if ai_template in TEMPLATES:
            key = ai_template
        else:
            key = guess_template(multi_first_title or text)
        has_place = _place_in_text(text) or any(item.get("location") for item in (ai_items or [])[:1])
        # 多事项时只看第 1 项自己的标题，免得别的事项里的“学习通”把线下考试改掉
        online_text = multi_first_title or text
        key = online_adjusted(key, online_text, has_place)
        draft.template = key
        draft.save(update_fields=["template", "updated_at"])
        _say(draft, AssistantTurn.ROLE_ASSISTANT, f"看起来是「{TEMPLATES[key].label}」，按这个模板继续。")

    if draft.status == AssistantDraft.STATUS_CONFIRMING:
        # 第 15 批：深度思考开启时，待确认阶段的话交给 AI 回答，或按原话修改草稿
        if ai_edits:
            _apply_chat_edits(draft, ai_edits)
            _say(draft, AssistantTurn.ROLE_ASSISTANT, ai_reply or CHAT_EDIT_REPLY)
            _advance(draft, now)
        else:
            _say(draft, AssistantTurn.ROLE_ASSISTANT, ai_reply or CONFIRMING_GUIDE_MESSAGE)
        return draft

    if is_new_input and ai_items and len(ai_items) >= 2:
        # D-17：新的一句通知且 AI 返回 2 项以上时完全以 AI 为准：
        # 跳过规则提取的事项、时间、地点（也跳过“时间已经过去”的
        # 提前返回），只用 AI 的结果；哪一项缺字段就追问哪一项。
        slots = dict(draft.slots)
        _merge_ai_fields(draft, slots, ai_items, now, True)
        if long_input:
            slots["body"] = normalize_body(text)
        draft.slots = slots
        draft.asking = ""
        draft.status = AssistantDraft.STATUS_COLLECTING
        draft.save(update_fields=["slots", "asking", "status", "queue", "updated_at"])
        _advance(draft, now)
        return draft

    tz = draft.classroom.timezone
    parsed_when, date_only = parse_when_detail(text, now, tz)
    location = extract_location(text)
    # 第 15 批：粘贴的长通知不再把整段当标题，取一句短标题，原文排版后另存为正文
    title_candidate = short_title(text) if long_input else clip_title(extract_title(text))
    slots = dict(draft.slots)
    asking = draft.asking
    if long_input:
        slots["body"] = normalize_body(text)
        if ai_items:
            # 长通知时规则容易抓错时间（如先写活动时间、后写报名截止），以 AI 为准，规则只补缺
            if _merge_one_ai_item(draft, slots, ai_items[0], now):
                slots["ai_used"] = True
            if slots.get("due_at"):
                parsed_when = None

    if asking:
        if asking == "on_behalf_of":
            teacher = _teacher_by_label(draft.classroom, text)
            if teacher is None:
                teachers = class_teachers(draft.classroom)
                _say(draft, AssistantTurn.ROLE_ASSISTANT, ON_BEHALF_RETRY_MESSAGE,
                     [_teacher_choice_label(t, teachers) for t in teachers])
                return draft
            slots["on_behalf_of"] = str(teacher.pk)
            draft.slots = slots
            draft.asking = ""
            draft.save(update_fields=["slots", "asking", "updated_at"])
            _say(draft, AssistantTurn.ROLE_ASSISTANT,
                 f"好的，将代{_display_name(teacher)}发布。")
            _advance(draft, now)
            return draft
        if asking == "audience":
            plan = active_class_plan(draft.classroom)
            team = (
                Team.objects.filter(plan=plan, name=text).first()
                if plan is not None
                else None
            )
            if text != "全班" and team is None:
                _say(draft, AssistantTurn.ROLE_ASSISTANT, AUDIENCE_RETRY_MESSAGE,
                     _audience_choices(draft))
                return draft
            slots["audience"] = "class" if text == "全班" else text
            draft.slots = slots
            draft.asking = ""
            draft.save(update_fields=["slots", "asking", "updated_at"])
            _advance(draft, now)
            return draft
        elif asking == "team_setup":
            # 6B REQ-E-01：组队三选项；选临时组队继续追问方式→每组几人→（自选）截止时间
            if text == "不组队":
                slots["team_setup"] = "none"
                for key in ("team_mode", "team_size", "team_deadline"):
                    slots.pop(key, None)
                draft.slots = slots
                draft.asking = ""
                draft.save(update_fields=["slots", "asking", "updated_at"])
                _advance(draft, now)
                return draft
            if text == "用长期小组":
                if active_class_plan(draft.classroom) is None:
                    _say(draft, AssistantTurn.ROLE_ASSISTANT, TEAM_SETUP_RETRY_MESSAGE,
                         _team_setup_choices(draft))
                    return draft
                slots["team_setup"] = "long_term"
                draft.slots = slots
                draft.asking = ""
                draft.save(update_fields=["slots", "asking", "updated_at"])
                _advance(draft, now)
                return draft
            if text == "临时组队":
                slots["team_setup"] = "temp"
                draft.slots = slots
                draft.save(update_fields=["slots", "updated_at"])
                _asking_turn(draft, _TEAM_MODE_FIELD)
                return draft
            _say(draft, AssistantTurn.ROLE_ASSISTANT, TEAM_SETUP_RETRY_MESSAGE,
                 _team_setup_choices(draft))
            return draft
        elif asking == "team_mode":
            if text == "学生自选":
                slots["team_mode"] = "self"
            elif text == "系统随机":
                slots["team_mode"] = "random"
            else:
                _say(draft, AssistantTurn.ROLE_ASSISTANT, TEAM_MODE_RETRY_MESSAGE,
                     list(TEAM_MODE_CHOICES))
                return draft
            draft.slots = slots
            draft.save(update_fields=["slots", "updated_at"])
            _asking_turn(draft, _TEAM_SIZE_FIELD)
            return draft
        elif asking == "team_size":
            size = _parse_team_size(text)
            if size is None:
                _say(draft, AssistantTurn.ROLE_ASSISTANT, TEAM_SIZE_RETRY_MESSAGE,
                     list(TEAM_SIZE_CHOICES))
                return draft
            slots["team_size"] = size
            draft.slots = slots
            draft.save(update_fields=["slots", "updated_at"])
            if slots.get("team_mode") == "self":
                _asking_turn(draft, _TEAM_DEADLINE_FIELD)
            else:
                draft.asking = ""
                draft.save(update_fields=["asking", "updated_at"])
                _advance(draft, now)
            return draft
        elif asking == "team_deadline":
            parsed_deadline, _date_only = parse_when_detail(text, now, tz)
            deadline_choices = [label for label, _ in due_at_choices(now, tz)]
            if parsed_deadline is None:
                _say(draft, AssistantTurn.ROLE_ASSISTANT, TIME_RETRY_MESSAGE, deadline_choices)
                return draft
            if parsed_deadline <= now:
                _say(draft, AssistantTurn.ROLE_ASSISTANT, PAST_TIME_MESSAGE, deadline_choices)
                return draft
            # REQ-E-03：组队截止时间必须早于通知的截止 / 开始时间
            due = _load_due(slots)
            if due is not None and parsed_deadline >= due:
                _say(draft, AssistantTurn.ROLE_ASSISTANT, TEAM_DEADLINE_RETRY_MESSAGE,
                     deadline_choices)
                return draft
            slots["team_deadline"] = _iso(parsed_deadline)
            draft.slots = slots
            draft.asking = ""
            draft.save(update_fields=["slots", "asking", "updated_at"])
            _advance(draft, now)
            return draft
        elif asking == "due_at":
            if parsed_when is None:
                _say(draft, AssistantTurn.ROLE_ASSISTANT, TIME_RETRY_MESSAGE,
                     [label for label, _ in due_at_choices(now, tz)])
                return draft
            if parsed_when <= now:
                _keep_extracted(draft, slots, title_candidate, location)
                slots["due_at"] = ""
                draft.slots = slots
                draft.asking = "due_at"
                draft.save(update_fields=["slots", "asking", "updated_at"])
                _say(draft, AssistantTurn.ROLE_ASSISTANT, PAST_TIME_MESSAGE,
                     [label for label, _ in due_at_choices(now, tz)])
                return draft
            slots["due_at"] = _iso(parsed_when)
            slots["date_only"] = date_only
        elif asking == "title":
            slots["title"] = title_candidate or text
        elif asking == "location":
            slots["location"] = location or text
        elif asking == "remind_before":
            minutes = parse_remind(text)
            if minutes is None:
                _say(draft, AssistantTurn.ROLE_ASSISTANT, REMIND_RETRY_MESSAGE, list(REMIND_CHOICES))
                return draft
            slots["remind_before"] = minutes
        else:
            slots[asking] = text
        asking = ""

    if parsed_when is not None and not slots.get("due_at"):
        if parsed_when <= now:
            _keep_extracted(draft, slots, title_candidate, location)
            slots["due_at"] = ""
            draft.slots = slots
            draft.asking = "due_at"
            draft.save(update_fields=["slots", "asking", "updated_at"])
            _say(draft, AssistantTurn.ROLE_ASSISTANT, PAST_TIME_MESSAGE,
                 [label for label, _ in due_at_choices(now, tz)])
            return draft
        slots["due_at"] = _iso(parsed_when)
        slots["date_only"] = date_only
    if location and _needs(draft, "location") and not slots.get("location"):
        slots["location"] = location
    if title_candidate and not slots.get("title"):
        slots["title"] = title_candidate
    _merge_ai_fields(draft, slots, ai_items or [], now, is_new_input)

    draft.slots = slots
    draft.asking = asking
    draft.status = AssistantDraft.STATUS_COLLECTING
    draft.save(update_fields=["slots", "asking", "status", "queue", "updated_at"])
    _advance(draft, now)
    return draft


def parse_remind(text: str) -> int | None:
    """解析提醒时长，返回分钟数；“不提醒”返回 0；解析不出返回 None。

    支持快捷选项原文（“提前 1 小时”）与“N小时 / N分钟 / N天”。
    """
    cleaned = text.strip().replace(" ", "").replace("　", "")
    if cleaned == "不提醒":
        return 0
    match = _REMIND_RE.match(cleaned)
    if not match:
        return None
    value, unit = int(match.group(1)), match.group(2)
    minutes = value * (60 if unit == "小时" else 1440 if unit == "天" else 1)
    return minutes if 0 < minutes <= 1440 else None


def edit_field(draft: AssistantDraft, field: str, now: datetime | None = None) -> AssistantDraft:
    """确认卡片上点“修改某项”：回到 collecting，只追问这一项。

    D-3：field 为 on_behalf_of 时重新追问代哪位老师发布（多老师学委）。
    """
    now = now or timezone.now()
    if draft.status != AssistantDraft.STATUS_CONFIRMING:
        raise FlowError("NOT_CONFIRMING", "只有待确认的草稿才能修改")
    if field == "on_behalf_of":
        if not can_change_on_behalf(draft):
            raise FlowError("UNKNOWN_FIELD", "当前不能修改发布身份")
        _asking_turn(draft, _ON_BEHALF_FIELD)
        return draft
    if field == "audience":
        if not can_change_audience(draft):
            raise FlowError("UNKNOWN_FIELD", "当前不能修改发送对象")
        _asking_turn(draft, _AUDIENCE_FIELD)
        return draft
    if field == "team_setup":
        if not can_change_team_setup(draft):
            raise FlowError("UNKNOWN_FIELD", "当前不能设置组队")
        _asking_turn(draft, _TEAM_SETUP_FIELD)
        return draft
    try:
        spec = field_of(draft.template, field)
    except KeyError:
        raise FlowError("UNKNOWN_FIELD", "当前模板没有这个字段") from None
    _asking_turn(draft, spec)
    return draft


def confirm(draft: AssistantDraft, user, now: datetime | None = None) -> ConfirmResult | None:
    """确认发布：锁草稿的同一事务里复验权限、发布、建群消息、标记已发布。

    卡片生成后时间已过时（A-16）不发布：草稿退回追问时间并回复提示，
    返回 None 表示本次未发布。
    """
    now = now or timezone.now()
    if draft.intent == "followup":
        return _confirm_followup(draft, user, now)
    stale_audience = False
    stale_team = False
    invalid_team_audience = False
    stale_team_deadline = False
    with transaction.atomic():
        locked = AssistantDraft.objects.select_for_update().get(pk=draft.pk)
        if locked.status == AssistantDraft.STATUS_PUBLISHED:
            return ConfirmResult(locked.notice, _publish_result_text(locked.notice)[1])
        if locked.status != AssistantDraft.STATUS_CONFIRMING:
            raise FlowError("NOT_CONFIRMING", "必填项还没补齐，暂时不能发布")
        if not can_publish(user, locked.classroom):
            raise FlowError("PUBLISH_FORBIDDEN", "发布人未在本班授权名单")

        # D-2：学委确认时缺代发身份（旧草稿/走到卡片后才成为学委）：
        # 不发布，退回追问代哪位老师；本班无老师则提示后留在确认卡片。
        if _is_monitor_publisher(user, locked.classroom) and not locked.slots.get("on_behalf_of"):
            if not class_teachers(locked.classroom):
                _say(locked, AssistantTurn.ROLE_ASSISTANT, NO_TEACHER_MESSAGE)
                return None
            _say(locked, AssistantTurn.ROLE_ASSISTANT, ON_BEHALF_MISSING_MESSAGE)
            _asking_turn(locked, _ON_BEHALF_FIELD)
            return None

        slots, _filled = with_defaults(locked.template, locked.slots)
        due = _load_due(slots)
        if due is not None and due <= now:
            locked.slots = dict(locked.slots, due_at="")
            locked.status = AssistantDraft.STATUS_COLLECTING
            locked.asking = "due_at"
            locked.save(update_fields=["slots", "status", "asking", "updated_at"])
            _say(locked, AssistantTurn.ROLE_ASSISTANT, PAST_TIME_MESSAGE,
                 [label for label, _ in due_at_choices(now, locked.classroom.timezone)],
                 kind=AssistantTurn.KIND_ASK)
            return None
        remind = slots.get("remind_before")
        if remind is not None and int(remind) and due is not None:
            remind, _adjusted = effective_remind(int(remind), due, now)
        elif remind is not None:
            remind = int(remind) or None
        details = {key: slots[key] for key in DETAILS_FIELDS if slots.get(key)}

        # 6A REQ-C-02：发布前复验小组名确实存在于当前方案（防伪造）。
        # 方案在卡片生成后被结束等情形：不发布，退回追问对象（REQ-C-06）；
        # FlowError 在事务提交后抛出，保证退回追问的改动先落库。
        audience = slots.get("audience") or "class"
        audience_type = "class"
        audience_label = ""
        if audience != "class":
            plan = active_class_plan(locked.classroom)
            team = (
                Team.objects.filter(plan=plan, name=audience).first()
                if plan is not None
                else None
            )
            if team is None:
                slots.pop("audience", None)
                locked.slots = slots
                locked.save(update_fields=["slots", "updated_at"])
                _asking_turn(locked, _AUDIENCE_FIELD)
                stale_audience = True
            else:
                audience_type = "group"
                audience_label = audience

        # D-6：查重前先锁班级（锁顺序与 publish_notice 一致：先草稿后班级），
        # 防止两个人同时确认各发一条相同通知。
        Classroom.objects.select_for_update().get(pk=locked.classroom_id)
        # REQ-B-02：confirm 时复检重复——卡片没提示过的新重复拦下，重新出带提示的
        # 卡片；E-8：查重同时比较发送对象（audience_label），不同小组不误报。
        duplicate = _find_duplicate(locked.classroom, slots["title"], due, audience_label)
        if duplicate is not None and slots.get("dup_warned") != duplicate.short_code:
            _say(locked, AssistantTurn.ROLE_ASSISTANT,
                 "确认前发现已有相同通知，请核对后再决定。",
                 kind=AssistantTurn.KIND_REPLY)
            _say(locked, AssistantTurn.ROLE_ASSISTANT,
                 confirmation_card(locked, now), kind=AssistantTurn.KIND_CARD)
            return None

        on_behalf = None
        teacher_pk = slots.get("on_behalf_of")
        if teacher_pk:
            on_behalf = _teacher_by_pk(locked.classroom, teacher_pk)
            if on_behalf is None:
                raise FlowError("INVALID_ON_BEHALF", "代发的老师不属于本班，请重新选择")

        # 6B 组队校验（先检查、后建方案）：
        # F-3：发送对象是某个小组时不允许临时组队——临时方案按全班人数
        # 建组，会把没收到通知的同学也分进去。
        # F-4：临时方案的创建挪到所有检查都通过之后（紧挨 publish_notice），
        # 避免对象失效时不发布却留下已建好的方案。
        # F-5：组队截止时间必须早于通知的截止 / 开始时间，否则退回重新追问。
        notice_team_plan = None
        setup = slots.get("team_setup") or "none"
        if setup == "temp" and audience_type == "group":
            slots.pop("team_setup", None)
            for key in ("team_mode", "team_size", "team_deadline"):
                slots.pop(key, None)
            locked.slots = slots
            locked.save(update_fields=["slots", "updated_at"])
            _asking_turn(locked, _TEAM_SETUP_FIELD)
            invalid_team_audience = True
        elif setup == "temp" and slots.get("team_deadline"):
            team_deadline = datetime.fromisoformat(slots["team_deadline"])
            if due is not None and team_deadline >= due:
                slots.pop("team_deadline", None)
                locked.slots = slots
                locked.save(update_fields=["slots", "updated_at"])
                _asking_turn(locked, _TEAM_DEADLINE_FIELD)
                stale_team_deadline = True
        if setup == "long_term":
            notice_team_plan = active_class_plan(locked.classroom)
            if notice_team_plan is None:
                slots.pop("team_setup", None)
                locked.slots = slots
                locked.save(update_fields=["slots", "updated_at"])
                _asking_turn(locked, _TEAM_SETUP_FIELD)
                stale_team = True

        if not stale_audience and not stale_team and not invalid_team_audience and not stale_team_deadline:
            # 6B REQ-E-05：所有检查通过后，同一事务里创建临时方案并写到
            # Notice.team_plan；系统随机模式当场补齐（F-4：紧挨 publish_notice）。
            if setup == "temp":
                team_deadline = (
                    datetime.fromisoformat(slots["team_deadline"])
                    if slots.get("team_deadline")
                    else None
                )
                notice_team_plan = create_temp_plan(
                    locked.classroom, slots["title"], int(slots["team_size"]),
                    slots["team_mode"], team_deadline,
                )
                if slots["team_mode"] == "random":
                    random_fill(notice_team_plan)
            try:
                notice = publish_notice(
                    classroom=locked.classroom,
                    author=user,
                    item=PublishItem(
                        title=slots["title"],
                        audience_type=audience_type,
                        audience_label=audience_label,
                        due_at=due,
                        remind_before_minutes=int(remind) if remind is not None else None,
                        evidence=slots["title"],
                    ),
                    template=locked.template,
                    details=details,
                    on_behalf_of=on_behalf,
                    notice_team_plan=notice_team_plan,
                )
            except PublishError as exc:
                # REQ-B-03（原审查 B6）：发布失败转成对话内提示，不 500
                raise FlowError("PUBLISH_FAILED", f"发布失败：{exc.message}") from exc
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
            remaining = [entry.get("title", "") for entry in (locked.queue or [])]
            index = int(locked.slots.get("queue_index") or 1) if remaining else None
            text, sent = _publish_result_text(notice, index=index)
            if remaining:
                _say(locked, AssistantTurn.ROLE_ASSISTANT,
                     f"{text}还有 {len(remaining)} 项：{'、'.join(remaining)}",
                     list(QUEUE_NEXT_CHOICES), kind=AssistantTurn.KIND_PUBLISHED)
            else:
                _say(locked, AssistantTurn.ROLE_ASSISTANT,
                     text,
                     kind=AssistantTurn.KIND_PUBLISHED)
            return ConfirmResult(notice, sent)
    if stale_audience:
        raise FlowError("INVALID_AUDIENCE", "这个小组已经不存在，请重新选择对象")
    if stale_team:
        raise FlowError("STALE_TEAM_PLAN", "这个长期小组已经不存在，请重新设置组队")
    if invalid_team_audience:
        raise FlowError("TEAM_AUDIENCE_CONFLICT", "只发给小组时不能临时组队，请重新设置组队")
    if stale_team_deadline:
        raise FlowError("STALE_TEAM_DEADLINE", TEAM_DEADLINE_RETRY_MESSAGE)
    return None


def discard(draft: AssistantDraft) -> AssistantDraft:
    """放弃草稿：标为 discarded 并清空队列，之后可以开始新草稿（REQ-D-04）。"""
    draft.status = AssistantDraft.STATUS_DISCARDED
    draft.asking = ""
    draft.queue = []
    draft.save(update_fields=["status", "asking", "queue", "updated_at"])
    _say(draft, AssistantTurn.ROLE_ASSISTANT, "已放弃本次草稿。")
    return draft


def _publish_result_text(notice, index: int | None = None) -> tuple[str, int]:
    """发布结果文案：人数按该通知未撤销 Assignment 数（待办人数）计，
    不按私聊条数计——名册里没有网站账号的学生收不到私聊但有待办。

    有人没有账号时句末追加提示：名字按学号升序取 Student.name，
    最多列 3 个（顿号分隔），超过 3 个写“第一个名字等 J 位”。
    """
    rows = list(
        notice.assignment_set.filter(revoked_at__isnull=True)
        .select_related("student__web_user")
        .order_by("student__student_no")
    )
    count = len(rows)
    prefix = f"已发布第 {index} 项，" if index is not None else ""
    text = f"{prefix}已发布给 {count} 位同学，并在{notice.classroom.name}群里发了通知。"
    missing = [r.student for r in rows if r.student.web_user is None]
    if missing:
        if len(missing) > 3:
            names = f"{missing[0].name}等 {len(missing)} 位"
        else:
            names = "、".join(s.name for s in missing)
        text += f"其中 {len(missing)} 位（{names}）还没有网站账号，暂时收不到私聊。"
    return text, count


def _advance(draft: AssistantDraft, now: datetime) -> None:
    """都齐了就进入确认并给卡片；否则追问下一个缺少的必填项。

    学委代发：先确定代哪位老师（自动选中/追问/本班无老师禁止），
    再进入模板字段收集（5B REQ-A-02）。
    """
    if not _ensure_on_behalf(draft, dict(draft.slots)):
        return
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
    _say(draft, AssistantTurn.ROLE_ASSISTANT, confirmation_card(draft, now), kind=AssistantTurn.KIND_CARD)


def ensure_card(draft: AssistantDraft, now: datetime | None = None) -> AssistantTurn | None:
    """B-8 兜底：草稿待确认但找不到 card 消息时补发一张并返回。

    kind 迁移前的旧草稿所有消息都是 reply，找不到确认卡片；
    页面加载时调用本函数恢复“确认发布”等按钮（C-4：入口层只调用，不建消息）。
    """
    if draft.status != AssistantDraft.STATUS_CONFIRMING:
        return None
    card = draft.turns.filter(
        role=AssistantTurn.ROLE_ASSISTANT, kind=AssistantTurn.KIND_CARD
    ).last()
    if card is not None:
        return card
    return _say(draft, AssistantTurn.ROLE_ASSISTANT,
                confirmation_card(draft, now), kind=AssistantTurn.KIND_CARD)


def post_reply(draft: AssistantDraft, text: str) -> None:
    """入口层转发的一条普通回复（如 FlowError 提示）。"""
    _say(draft, AssistantTurn.ROLE_ASSISTANT, text)


def confirmation_card(draft: AssistantDraft, now: datetime | None = None) -> str:
    """确认卡片文案：班级、对象、事项、时间、地点、材料、链接与提醒。

    提醒行显示实际生效的值（B-5）：来不及的档位自动降档并注明。
    """
    now = now or timezone.now()
    if draft.intent == "followup":
        return _followup_card(draft)
    slots, filled = with_defaults(draft.template, draft.slots)
    classroom = draft.classroom
    audience_count = Membership.objects.filter(classroom=classroom, active=True).count()
    audience_line = f"对象：全班 {audience_count} 人"
    audience_name = slots.get("audience")
    plan = active_class_plan(classroom)
    unassigned_note = ""
    if audience_name and audience_name != "class" and plan is not None:
        team = Team.objects.filter(plan=plan, name=audience_name).first()
        if team is not None:
            team_count = TeamMember.objects.filter(team=team, membership__active=True).count()
            audience_line = f"对象：{audience_name} {team_count} 人"
            if plan.mode == "self":
                unassigned_count = unassigned_members(plan).count()
                if unassigned_count:
                    unassigned_note = f"还有 {unassigned_count} 人没分组，不会收到这条通知"
    lines = [f"班级：{classroom.name}", audience_line, f"事项：{slots['title']}"]
    if unassigned_note:
        lines.insert(2, unassigned_note)
    total = slots.get("queue_total")
    if total and int(total) > 1:
        index = int(slots.get("queue_index") or 1)
        lines.insert(0, f"第 {index}/{total} 项")
    teacher_pk = slots.get("on_behalf_of")
    if teacher_pk:
        teacher = _teacher_by_pk(classroom, teacher_pk)
        if teacher is not None:
            lines.insert(1, f"发布身份：{_display_name(draft.user)}代{_display_name(teacher)}")
    due = _load_due(slots)
    if due is not None:
        local = _local(due, classroom.timezone)
        note = "（未写具体时间，按 18:00）" if slots.get("date_only") else ""
        lines.append(f"{time_label(draft.template)}：{local.month}月{local.day}日 {local.hour:02d}:{local.minute:02d}{note}")
    labels = {"location": "地点", "materials": "材料", "link": "链接", "submit_method": "提交方式"}
    for key, label in labels.items():
        if slots.get(key):
            lines.append(f"{label}：{slots[key]}")
    if slots.get("highlights"):
        lines.append("要点（摘自原文）：")
        lines.extend(f"· {point}" for point in slots["highlights"])
    remind = slots.get("remind_before")
    if remind is not None and int(remind) and due is not None:
        effective, adjusted = effective_remind(int(remind), due, now)
        defaulted = any(f.key == "remind_before" for f in filled)
        if effective is None:
            lines.append(f"提醒：不提醒（离{time_label(draft.template)}不足 "
                         f"{duration_text(int(remind))}，已自动调整）")
        elif adjusted:
            lines.append(f"提醒：{remind_text(effective, draft.template)}（离"
                         f"{time_label(draft.template)}不足 {duration_text(int(remind))}，已自动调整）")
        else:
            suffix = "（默认）" if defaulted else ""
            lines.append(f"提醒：{remind_text(effective, draft.template)}{suffix}")
    elif remind is not None:
        lines.append(f"提醒：{remind_text(int(remind), draft.template)}")
    team_line = _team_setup_line(slots, classroom)
    if team_line:
        lines.append(team_line)
    if slots.get("body"):
        lines.append(f"全文：已附原文（{len(slots['body'])} 字），同学可在通知里展开查看")
    audience_name = slots.get("audience")
    audience_label = audience_name if audience_name and audience_name != "class" else ""
    duplicate = _find_duplicate(classroom, slots["title"], due, audience_label)
    warned = duplicate.short_code if duplicate is not None else ""
    if draft.slots.get("dup_warned") != warned:
        draft.slots = dict(draft.slots, dup_warned=warned)
        draft.save(update_fields=["slots", "updated_at"])
    if duplicate is not None:
        lines.insert(0, f"⚠ 已有相同通知 {duplicate.short_code}，确认后会再发一次")
        lines.append("确认无误请点“仍要发布”。")
    else:
        lines.append("确认无误请点“确认发布”。")
    if draft.slots.get("ai_used"):
        lines.append("（部分内容由 AI 识别，请核对）")
    return "\n".join(lines)


def _find_duplicate(classroom, title: str, due, audience_label: str = ""):
    """查同班 active 通知里当前版本标题、截止时间与发送对象均相同的（5B REQ-B-01）。

    D-5：一条 JOIN 查询直接定位，返回最新的重复 Notice，没有返回 None。
    E-8：audience_label 也相同才算重复——给不同小组发同名同时间的通知不误报。
    """
    if due is None:
        return None
    revision = (
        NoticeRevision.objects.filter(
            notice__classroom=classroom,
            notice__status=Notice.STATUS_ACTIVE,
            revision=F("notice__current_revision"),
            title=title,
            due_at=due,
            audience_label=audience_label,
        )
        .select_related("notice")
        .order_by("-notice__created_at")
        .first()
    )
    return revision.notice if revision is not None else None


def _followup_command(text, now=None, tz_name="Asia/Shanghai"):
    match = re.search(r"(?<![A-Za-z0-9])([A-Za-z]+-\d+)(?!\d)", text, re.I)
    if not match:
        return None
    has_time = parse_when(text, now or timezone.now(), tz_name) is not None
    action = ("revise" if any(word in text for word in ("延期", "改到", "改时间"))
              else "cancel" if "取消" in text else "remind" if "催" in text or "提醒" in text
              else "revise" if has_time else None)
    return (match.group().upper(), action) if action else None


def _followup_notice(draft, user):
    notice = Notice.objects.filter(
        pk=draft.notice_id, classroom_id__in=managed_class_ids(user)
    ).select_related("classroom").first()
    allowed = can_remind if draft.slots.get("action") == "remind" else can_manage_class
    if notice is None:
        raise FlowError("NOT_FOUND", "没有找到这条通知")
    if not allowed(user, notice.classroom):
        raise FlowError("FORBIDDEN", "学委不能取消或修改通知，可以请老师操作；催办可以直接用")
    if notice.status != Notice.STATUS_ACTIVE:
        raise FlowError("INACTIVE", "通知已取消" if notice.status == Notice.STATUS_CANCELLED else "通知已归档")
    return notice


def _followup_card(draft):
    notice = _followup_notice(draft, draft.user)
    revision = NoticeRevision.objects.get(notice=notice, revision=notice.current_revision)
    count = notice.assignment_set.filter(done_at__isnull=True, revoked_at__isnull=True).count()
    target = f"{notice.short_code}「{revision.title}」"
    action = draft.slots["action"]
    if action == "revise":
        old = _local(revision.due_at, notice.classroom.timezone).strftime("%m月%d日 %H:%M") if revision.due_at else "未设置"
        new = _local(_load_due(draft.slots), notice.classroom.timezone).strftime("%m月%d日 %H:%M")
        text = f"要把 {target}的截止时间从 {old} 改到 {new}"
    else:
        text = f"要{'取消' if action == 'cancel' else '催办'} {target}"
    return f"{text}，会私聊通知 {count} 位还没完成的同学。"


def _handle_followup(draft, text, now):
    command = _followup_command(text, now, draft.classroom.timezone if draft.classroom else "Asia/Shanghai")
    if draft.intent != "followup" and command is None:
        return False
    if command and draft.intent == "publish" and (draft.template or draft.slots):
        pending = draft.slots.get("pending_followup")
        if pending is None:
            pending = {"asking": draft.asking, "status": draft.status}
        pending["text"] = text
        draft.slots = dict(draft.slots, pending_followup=pending)
        draft.asking = "followup_switch"
        draft.status = AssistantDraft.STATUS_COLLECTING
        draft.save(update_fields=["slots", "asking", "status", "updated_at"])
        _say(draft, AssistantTurn.ROLE_ASSISTANT,
             f"当前草稿还没发，先放弃它再处理 {command[0]}？",
             ["放弃草稿并继续", "先不处理"], kind=AssistantTurn.KIND_ASK)
        return True
    if draft.status == AssistantDraft.STATUS_CONFIRMING:
        _say(draft, AssistantTurn.ROLE_ASSISTANT, "请先确认或放弃当前操作。")
        return True
    if command:
        code, action = command
        notice = Notice.objects.filter(short_code=code, classroom_id__in=managed_class_ids(draft.user)).first()
        if notice is None:
            raise FlowError("NOT_FOUND", "没有找到这条通知")
        draft.notice = notice
        draft.slots = {"action": action, "revision": notice.current_revision}
        _followup_notice(draft, draft.user)
        draft.intent = "followup"
        draft.classroom = notice.classroom
        draft.template = ""
        draft.queue = []
    _followup_notice(draft, draft.user)
    if draft.slots["action"] == "revise":
        due = parse_when(text, now, draft.classroom.timezone)
        if due is None or due <= now:
            draft.asking = "due_at"
            draft.save()
            _say(draft, AssistantTurn.ROLE_ASSISTANT, TIME_RETRY_MESSAGE if due is None else PAST_TIME_MESSAGE,
                 [label for label, _ in due_at_choices(now, draft.classroom.timezone)], kind=AssistantTurn.KIND_ASK)
            return True
        draft.slots["due_at"] = _iso(due)
    draft.status = AssistantDraft.STATUS_CONFIRMING
    draft.asking = ""
    draft.save()
    _say(draft, AssistantTurn.ROLE_ASSISTANT, _followup_card(draft), kind=AssistantTurn.KIND_CARD)
    return True


def _confirm_followup(draft, user, now):
    with transaction.atomic():
        locked = AssistantDraft.objects.select_for_update().get(pk=draft.pk)
        if locked.user_id != user.pk:
            raise FlowError("NOT_FOUND", "没有找到这条通知")
        if locked.status == AssistantDraft.STATUS_PUBLISHED:
            return ConfirmResult(locked.notice, 0)
        if locked.status != AssistantDraft.STATUS_CONFIRMING:
            raise FlowError("NOT_CONFIRMING", "请先补齐信息")
        Notice.objects.select_for_update().get(pk=locked.notice_id)
        notice = _followup_notice(locked, user)
        action = locked.slots["action"]
        try:
            if action == "revise":
                due = _load_due(locked.slots)
                if due <= now:
                    locked.status = AssistantDraft.STATUS_COLLECTING
                    return _handle_followup(locked, "", now)
                notice = revise_notice(notice_id=notice.pk, actor=user.username, actor_user=user,
                                       changes={"due_at": due}, expected_revision=locked.slots["revision"])
                message = "已修改截止时间，并私聊通知未完成的同学。"
            elif action == "cancel":
                cancel_notice(notice, user.username, user)
                message = "已取消通知，并私聊通知未完成的同学。"
            else:
                sent = remind_notice(notice, user.username, user, now=now)
                message = f"已催办，私聊提醒 {sent} 位同学。"
        except (RemindError, ReviseError) as exc:
            raise FlowError("FOLLOWUP_FAILED", exc.message) from exc
        locked.status = AssistantDraft.STATUS_PUBLISHED
        locked.save(update_fields=["status", "updated_at"])
        _say(locked, AssistantTurn.ROLE_ASSISTANT, message, kind=AssistantTurn.KIND_PUBLISHED)
        return ConfirmResult(notice, 0)
