"""通知 Agent 的输入纠错与上下文决策。"""
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.utils import timezone

from apps.workflows.publish_notice import PublishItem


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
