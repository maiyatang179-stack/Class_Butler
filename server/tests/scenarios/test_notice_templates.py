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


def test_due_at_choices_on_friday():
    now = datetime(2026, 11, 27, 11, 0, tzinfo=UTC)  # 周五 19:00 北京时间
    choices = due_at_choices(now, "Asia/Shanghai")
    assert choices[0][1] == datetime(2026, 11, 27, 10, 0, tzinfo=UTC)
    assert choices[1][1] == datetime(2026, 11, 28, 10, 0, tzinfo=UTC)
    assert choices[2][1] == datetime(2026, 11, 27, 10, 0, tzinfo=UTC)  # 周五当天，今天即本周五


def test_guess_template_keywords():
    cases = {
        "明天交作业": "homework",
        "提交实训报告": "homework",
        "周五晚开会": "gathering",
        "去操场集合": "gathering",
        "班费缴纳": "materials",
        "收材料": "materials",
        "运动会报名": "signup",
        "填问卷": "signup",
        "期中考试": "exam",
        "通知家长开会": "gathering",
    }
    for text, expected in cases.items():
        assert guess_template(text) == expected, text


def test_guess_template_falls_back_to_other():
    assert guess_template("随便说点什么") == "other"
    assert guess_template("") == "other"
