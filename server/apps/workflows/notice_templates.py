"""常用通知模板与必填项配置：纯数据与纯函数，不访问数据库。

模板定义每个通知类型的必填项、可选默认值与追问语；对话流程
（assistant_flow）读取这里的配置逐项追问并生成确认卡片。
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

UTC = ZoneInfo("UTC")


@dataclass(frozen=True)
class FieldSpec:
    key: str
    label: str
    question: str
    required: bool = True
    default: object = None


@dataclass(frozen=True)
class TemplateSpec:
    key: str
    label: str
    fields: tuple[FieldSpec, ...]


def _field(key: str, label: str, question: str, required: bool = True, default: object = None) -> FieldSpec:
    return FieldSpec(key=key, label=label, question=question, required=required, default=default)


TEMPLATES: dict[str, TemplateSpec] = {
    "homework": TemplateSpec(
        key="homework",
        label="交作业",
        fields=(
            _field("title", "事项", "要通知的事项是什么？"),
            _field("due_at", "截止时间", "什么时候截止？"),
            _field("remind_before", "提醒", "提前多久提醒？", required=False, default=120),
            _field("submit_method", "提交方式", "怎么提交？", required=False),
        ),
    ),
    "gathering": TemplateSpec(
        key="gathering",
        label="集合/活动",
        fields=(
            _field("title", "事项", "要通知的事项是什么？"),
            _field("due_at", "开始时间", "什么时候开始？"),
            _field("location", "地点", "地点在哪里？"),
            _field("remind_before", "提醒", "提前多久提醒？", required=False, default=60),
        ),
    ),
    "materials": TemplateSpec(
        key="materials",
        label="收材料/缴费",
        fields=(
            _field("title", "事项", "要通知的事项是什么？"),
            _field("due_at", "截止时间", "什么时候截止？"),
            _field("materials", "材料或金额", "要收什么材料或多少钱？"),
            _field("remind_before", "提醒", "提前多久提醒？", required=False, default=1440),
        ),
    ),
    "signup": TemplateSpec(
        key="signup",
        label="报名/问卷",
        fields=(
            _field("title", "事项", "要通知的事项是什么？"),
            _field("due_at", "截止时间", "什么时候截止？"),
            _field("link", "链接或报名方式", "链接或报名方式是什么？"),
        ),
    ),
    "exam": TemplateSpec(
        key="exam",
        label="考试",
        fields=(
            _field("title", "科目", "考哪一科？"),
            _field("due_at", "考试时间", "什么时候考试？"),
            _field("location", "地点", "地点在哪里？"),
            _field("remind_before", "提醒", "提前多久提醒？", required=False, default=1440),
        ),
    ),
    "other": TemplateSpec(
        key="other",
        label="其他",
        fields=(
            _field("title", "事项", "要通知的事项是什么？"),
            _field("due_at", "截止时间", "什么时候截止？"),
        ),
    ),
}

AUDIENCE_DEFAULT = ("class", "")

DUE_AT_CHOICE_LABELS = ("今天 18:00", "明天 18:00", "本周五 18:00")

TIME_LABELS = {"gathering": "开始", "exam": "考试"}

KEYWORD_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("signup", ("报名", "问卷")),
    ("exam", ("考试",)),
    ("materials", ("收集", "收取", "缴费", "交钱", "班费", "材料")),
    ("gathering", ("集合", "活动", "开会", "班会")),
    ("homework", ("作业", "提交")),
)


def get_template(key: str) -> TemplateSpec:
    return TEMPLATES[key]


def template_buttons() -> list[tuple[str, str]]:
    return [(spec.key, spec.label) for spec in TEMPLATES.values()]


def time_label(template: str) -> str:
    """按模板返回时间的叫法：集合用“开始”、考试用“考试”、其余“截止”。"""
    return TIME_LABELS.get(template, "截止")


def duration_text(minutes: int) -> str:
    """分钟数换算为时长文字，如 1440 → “1 天”、90 → “90 分钟”。"""
    if minutes % 1440 == 0:
        return f"{minutes // 1440} 天"
    if minutes % 60 == 0:
        return f"{minutes // 60} 小时"
    return f"{minutes} 分钟"


def remind_text(minutes: int, template: str) -> str:
    """提醒换算成文字；minutes 为 0 表示不提醒。"""
    if not minutes:
        return "不提醒"
    return f"{time_label(template)}前 {duration_text(minutes)}"


REMIND_FALLBACKS = (1440, 120, 60)


def effective_remind(minutes: int, due, now) -> tuple[int | None, bool]:
    """算实际生效的提醒分钟数（B-5）。

    期望档来得及就直接用；来不及才自动换成还来得及的最长档
    （1 天 → 2 小时 → 1 小时），都来不及就不提醒。
    返回 (实际分钟数或 None, 是否调整过)。
    """
    if not minutes:
        return None, False
    if (due - timedelta(minutes=minutes)) > now:
        return minutes, False
    for candidate in sorted(REMIND_FALLBACKS, reverse=True):
        if (due - timedelta(minutes=candidate)) > now:
            return candidate, True
    return None, True


def field_of(template: str, key: str) -> FieldSpec:
    for f in TEMPLATES[template].fields:
        if f.key == key:
            return f
    raise KeyError(f"模板 {template} 没有字段 {key}")


def next_missing(template: str, slots: dict) -> FieldSpec | None:
    """返回下一个缺少的必填项；都齐了返回 None。"""
    for f in TEMPLATES[template].fields:
        if f.required and not slots.get(f.key):
            return f
    return None


def with_defaults(template: str, slots: dict) -> tuple[dict, list[FieldSpec]]:
    """补上可选字段的默认值，返回 (合并后的 slots, 补了默认值的字段)。"""
    merged = dict(slots)
    filled = []
    for f in TEMPLATES[template].fields:
        if not f.required and f.default is not None and merged.get(f.key) in (None, ""):
            merged[f.key] = f.default
            filled.append(f)
    return merged, filled



def due_at_choices(now: datetime, tz_name: str) -> list[tuple[str, datetime]]:
    """due_at 追问的快捷选项，按当前时间和班级时区换算为 UTC 时间。"""
    tz = ZoneInfo(tz_name)
    local = now.astimezone(tz)
    today_at_18 = local.replace(hour=18, minute=0, second=0, microsecond=0)
    offsets = (0, 1, (4 - local.weekday()) % 7)
    return [
        (label, (today_at_18 + timedelta(days=offset)).astimezone(UTC))
        for label, offset in zip(DUE_AT_CHOICE_LABELS, offsets, strict=True)
    ]


def guess_template(text: str) -> str:
    """未选模板时按关键词猜模板，猜不出用 other。"""
    for key, words in KEYWORD_RULES:
        if any(word in text for word in words):
            return key
    return "other"
