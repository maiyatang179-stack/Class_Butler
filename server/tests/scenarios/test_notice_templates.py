"""通知模板配置：必填项、默认值、追问语与快捷选项换算的纯函数测试。"""

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from apps.workflows.notice_templates import (
    due_at_choices,
    guess_template,
    next_missing,
    template_buttons,
    with_defaults,
)

UTC = ZoneInfo("UTC")


def test_six_templates_exist():
    buttons = template_buttons()
    assert [key for key, _ in buttons] == [
        "homework", "gathering", "materials", "signup", "exam", "other",
    ]
    assert [label for _, label in buttons] == [
        "交作业", "集合/活动", "收材料/缴费", "报名/问卷", "考试", "其他",
    ]


REQUIRED_FIELDS = {
    "homework": ("title", "due_at"),
    "gathering": ("title", "due_at", "location"),
    "materials": ("title", "due_at", "materials"),
    "signup": ("title", "due_at", "link"),
    "exam": ("title", "due_at", "location"),
    "other": ("title", "due_at"),
}

DEFAULT_MINUTES = {"homework": 120, "gathering": 60, "materials": 1440, "exam": 1440}


@pytest.mark.parametrize("template,keys", sorted(REQUIRED_FIELDS.items()))
def test_required_fields_follow_order(template, keys):
    slots = {}
    for expected in keys:
        field = next_missing(template, slots)
        assert field is not None and field.key == expected
        slots[expected] = "值"
    assert next_missing(template, slots) is None


@pytest.mark.parametrize("template,minutes", sorted(DEFAULT_MINUTES.items()))
def test_with_defaults_fills_remind_before(template, minutes):
    slots = {key: "值" for key in REQUIRED_FIELDS[template]}
    merged, filled = with_defaults(template, slots)
    assert merged["remind_before"] == minutes
    assert [f.key for f in filled] == ["remind_before"]


def test_with_defaults_keeps_user_value_and_empty_optional():
    slots = {"title": "交作业", "due_at": "11月26日 18:00", "remind_before": 30, "submit_method": ""}
    merged, filled = with_defaults("homework", slots)
    assert merged["remind_before"] == 30
    assert merged["submit_method"] == ""
    assert filled == []


def test_location_question_text():
    from apps.workflows.notice_templates import field_of

    field = field_of("gathering", "location")
    assert field.question == "地点在哪里？"
    assert field.label == "地点"


def test_due_at_choices_convert_to_utc_by_class_timezone():
    now = datetime(2026, 11, 23, 9, 0, tzinfo=UTC)  # 周一 17:00 北京时间
    choices = due_at_choices(now, "Asia/Shanghai")
    labels = [label for label, _ in choices]
    assert labels == ["今天 18:00", "明天 18:00", "本周五 18:00"]
    assert choices[0][1] == datetime(2026, 11, 23, 10, 0, tzinfo=UTC)
    assert choices[1][1] == datetime(2026, 11, 24, 10, 0, tzinfo=UTC)
    assert choices[2][1] == datetime(2026, 11, 27, 10, 0, tzinfo=UTC)


def test_due_at_choices_on_friday_after_18():
    """D-14：周五 19 点（北京）时“今天 18:00”已过，换成后天；始终 3 个未来选项。"""
    now = datetime(2026, 11, 27, 11, 0, tzinfo=UTC)  # 周五 19:00 北京时间
    choices = due_at_choices(now, "Asia/Shanghai")
    labels = [label for label, _ in choices]
    assert len(choices) == 3, "快捷选项始终保持 3 个"
    assert "今天 18:00" not in labels, "已过的今天 18:00 不得出现"
    for label, value in choices:
        assert value > now, f"{label} 必须是未来时间"
    assert choices[0][1] == datetime(2026, 11, 28, 10, 0, tzinfo=UTC)  # 明天


def test_due_at_choices_at_20_oclock_no_today():
    """D-14：20:00 时快捷选项里没有“今天 18:00”。"""
    tz = ZoneInfo("Asia/Shanghai")
    now = datetime(2026, 11, 24, 20, 0, tzinfo=tz)  # 周二 20:00 北京时间
    choices = due_at_choices(now, "Asia/Shanghai")
    labels = [label for label, _ in choices]
    assert "今天 18:00" not in labels
    assert len(choices) == 3
    for label, value in choices:
        assert value > now, f"{label} 必须是未来时间"
    assert labels == ["明天 18:00", "后天 18:00", "本周五 18:00"]


def test_due_at_choices_friday_same_as_tomorrow_extends():
    """D-14：本周五与明天同一天时顺延为别的日期。"""
    tz = ZoneInfo("Asia/Shanghai")
    now = datetime(2026, 11, 26, 9, 0, tzinfo=tz)  # 周四 17:00 前，周五=明天+1
    choices = due_at_choices(now, "Asia/Shanghai")
    labels = [label for label, _ in choices]
    assert len(choices) == 3
    assert labels[0] == "今天 18:00"
    days = [value for _, value in choices]
    assert len(set(days)) == 3, "三个选项不得重复"
    for value in days:
        assert value > now


@pytest.mark.parametrize("now", [
    datetime(2026, 11, day, hour, minute, tzinfo=ZoneInfo("Asia/Shanghai"))
    for day in range(23, 30)  # 2026-11-23 周一 ~ 11-29 周日
    for hour, minute in ((9, 0), (17, 59), (18, 0), (20, 0))
])
def test_due_at_choices_labels_parse_back(now):
    """D-18：每个快捷选项的文字都能解析回选项自身的时间，且晚于当前时间。"""
    from apps.workflows.assistant_flow import parse_when

    for label, value in due_at_choices(now, "Asia/Shanghai"):
        parsed = parse_when(label, now, "Asia/Shanghai")
        assert parsed == value, f"{label} 应解析回 {value}，实际得到 {parsed}"
        assert value > now, f"{label} 的时间必须晚于当前时间"


@pytest.mark.parametrize("now", [
    datetime(2026, 11, 28, 9, 0, tzinfo=ZoneInfo("Asia/Shanghai")),  # 周六
    datetime(2026, 11, 29, 9, 0, tzinfo=ZoneInfo("Asia/Shanghai")),  # 周日
])
def test_weekend_friday_label_is_next_friday(now):
    """D-18：周六/周日的周五选项写“下周五 18:00”，不再写“本周五 18:00”。"""
    labels = [label for label, _ in due_at_choices(now, "Asia/Shanghai")]
    assert "下周五 18:00" in labels
    assert "本周五 18:00" not in labels


def test_guess_template_keywords():
    cases = {
        "明天交作业": "homework",
        "提交实训报告": "homework",
        "交实验报告": "homework",
        "交报告": "homework",
        "周五晚开会": "gathering",
        "去操场集合": "gathering",
        "班费缴纳": "materials",
        "收材料": "materials",
        "运动会报名": "signup",
        "填问卷": "signup",
        "期中考试": "exam",
        "通知家长开会": "gathering",
        "提交活动报名表": "signup",
        "活动报名": "signup",
        "缴费说明": "materials",
        "交钱买班服": "materials",
    }
    for text, expected in cases.items():
        assert guess_template(text) == expected, text


def test_guess_template_negative_cases():
    """A-1/A-17：单字“收/缴”去掉后，收拾、收到、收看不再误判为收材料。"""
    assert guess_template("收拾教室") == "other"
    assert guess_template("确认收到通知") == "other"
    assert guess_template("收看讲座") == "other"
    assert guess_template("记录本整理") == "other"


def test_time_label_by_template():
    from apps.workflows.notice_templates import time_label

    assert time_label("gathering") == "开始"
    assert time_label("exam") == "考试"
    assert time_label("homework") == "截止"
    assert time_label("materials") == "截止"
    assert time_label("signup") == "截止"
    assert time_label("other") == "截止"


def test_remind_text_uses_time_label():
    from apps.workflows.notice_templates import remind_text

    assert remind_text(120, "homework") == "截止前 2 小时"
    assert remind_text(60, "gathering") == "开始前 1 小时"
    assert remind_text(1440, "exam") == "考试前 1 天"
    assert remind_text(0, "homework") == "不提醒"
    assert remind_text(90, "homework") == "截止前 90 分钟"
