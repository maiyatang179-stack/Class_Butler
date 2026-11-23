"""通知 Agent 的输入纠错、确定性指令解析与上下文决策。"""
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.utils import timezone

from apps.roster.models import GroupPlan, Membership
from apps.workflows.publish_notice import PublishItem

WEEKDAY_NAMES = {"周一": 0, "周二": 1, "周三": 2, "周四": 3, "周五": 4, "周六": 5, "周日": 6, "周天": 6}

COMMAND_PATTERN = re.compile(
    r"^(?P<audience>[^，。,]+?)"
    r"(?P<weekday>周[一二三四五六日天])?"
    r"(?P<hour>\d{1,2})点前交(?P<title>[^，。,]+?)"
    r"(?:，提前(?P<remind>\d+|[一两二三四五六七八九十]+)小时提醒)?[。.．]?$"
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
    """确定性指令解析：仅解析标题、时间、对象都明确的指令；信息不全返回 None。"""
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


def prepare(text):
    decisions = []
    # Arabic numerals take precedence when duplicated with adjacent Chinese numerals.
    normalized = re.sub(r"[一二两三四五六七八九十]+(\d+\s*(?:小时|分钟))", r"\1", text)
    if normalized != text:
        decisions.append("提醒数字混写，采用明确的阿拉伯数字")
    return normalized, decisions


def explicit_notice(text, room, sent_at):
    """明确日期的常见布置无需等待模型再次澄清。"""
    date = re.search(r"(\d{4})年(\d{1,2})月(\d{1,2})日\s*(\d{1,2})(?:点|:|：)(?:(\d{1,2})分?)?前", text)
    task = re.search(r"(?:提交|交)([^，。；\n]+)", text)
    if not date or not task:
        return None
    # Group audiences remain resolved through the class-aware model.
    if re.search(r"第.+?组|小组|组同学", text):
        return None
    parts = [int(x or 0) for x in date.groups()]
    try:
        due = datetime(*parts, tzinfo=ZoneInfo(room.timezone))
    except ValueError:
        return None
    reminder = re.search(r"提前\s*(\d+)\s*(小时|分钟)", text)
    minutes = int(reminder[1]) * (60 if reminder[2] == "小时" else 1) if reminder else None
    if due <= sent_at or (minutes is not None and not 0 <= minutes <= 1440):
        return None
    return PublishItem("提交" + task[1].strip(), "class", "", due, minutes, task[0])


def choose_reminder(data, sent_at):
    """未指定提醒时，按明确的默认策略生成可执行计划。"""
    due = datetime.fromisoformat(data["due_at"])
    if due.tzinfo is None:
        due = due.replace(tzinfo=timezone.get_current_timezone())
    decisions = data.setdefault("decisions", [])
    if data.get("remind_before_minutes") is None:
        if due - sent_at > timedelta(hours=2):
            data["remind_before_minutes"] = 120
            decisions.append("未指定提醒，默认截止前两小时提醒")
    elif due - timedelta(minutes=data["remind_before_minutes"]) <= sent_at:
        data["remind_before_minutes"] = None
        decisions.append("提前提醒时间已过，直接发布并跟进截止进度")
    return data
