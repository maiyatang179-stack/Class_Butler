"""第 17 批：线上完成的考试、网课不算“到场”类通知；地点必须像实际地点。

起因：WL-012“军事理论期末考试”在学习通上完成，却被当成考试模板，按钮显示“我会到场”，
地点规则还把“学习通上观看学习视频的进度达到70%可开始期末”当成了地点。
"""

import uuid
from datetime import UTC, datetime

import pytest
from django.urls import reverse

from apps.chat.models import AssistantDraft
from apps.interpretation.schemas import ExtractResult, PublishItem
from apps.roster.models import Membership, Student
from apps.workflows.assistant_flow import extract_location
from apps.workflows.notice_templates import online_adjusted, plausible_location

pytestmark = pytest.mark.django_db

_NOW = datetime(2026, 11, 24, 9, 0, tzinfo=UTC)

ONLINE_EXAM = (
    "❗❗❗军事理论期末考试：\n在学习通上观看学习视频的进度达到70%可开始期末考试，期末考试一共可以考三次，"
    "三次中取最高成就，学习通课程学习时间截止为12月20号（周日），没完成的同学一律视为缺考。请同学们在规定时间内按时完成。"
)


@pytest.fixture
def frozen(monkeypatch):
    import django.utils.timezone as djtz

    monkeypatch.setattr(djtz, "now", lambda: _NOW)


@pytest.fixture
def student_user(two_classes, django_user_model):
    user = django_user_model.objects.create_user("stu_online", password="pw")
    student = Student.objects.create(student_no="S500", name="线上学生", web_user=user)
    Membership.objects.create(classroom=two_classes.class_a, student=student)
    return user


def _post(client, **data):
    data["request_id"] = str(uuid.uuid4())
    return client.post("/assistant/", data)


def _draft(user):
    return AssistantDraft.objects.filter(user=user).order_by("-pk").first()


@pytest.mark.parametrize("value, ok", [
    ("J5-104报告厅", True),
    ("珠海校区图书馆8楼报告厅", True),
    ("学习通上观看学习视频的进度达到70%可开始期末", False),
    ("学习通", False),
    ("腾讯会议", False),
    ("", False),
])
def test_plausible_location(value, ok):
    assert plausible_location(value) is ok


def test_online_adjusted_keeps_real_gatherings():
    assert online_adjusted("exam", "学习通上完成期末考试", has_place=False) == "homework"
    assert online_adjusted("gathering", "明天线上直播班会", has_place=False) == "homework"
    assert online_adjusted("gathering", "明天下午3点到操场集合，线上报名", has_place=True) == "gathering"
    assert online_adjusted("exam", "12月20日9:00在J3-223考试", has_place=True) == "exam"
    assert online_adjusted("homework", "学习通交作业", has_place=False) == "homework"


def test_place_label_keeps_gathering(client, two_classes, frozen):
    client.force_login(two_classes.user_a)
    _post(client, action="thinking", value="off")
    _post(client, action="text", text="地点：体育馆\n明天下午3点集合，扫码线上签到")
    assert _draft(two_classes.user_a).template == "gathering"


def test_title_keeps_corner_brackets():
    from apps.workflows.notice_format import short_title

    assert short_title("「冬季讲座」报名通知\n请大家于12月3日前报名，名额有限先到先得") == "「冬季讲座」报名通知"


def test_location_rule_rejects_long_phrase():
    assert extract_location(ONLINE_EXAM) == ""
    assert extract_location("明天下午3点到操场集合") == "操场"


def test_online_exam_rules_only_is_a_task(client, two_classes, frozen, student_user):
    client.force_login(two_classes.user_a)
    _post(client, action="thinking", value="off")
    _post(client, action="text", text=ONLINE_EXAM)
    draft = _draft(two_classes.user_a)
    assert draft.template == "homework"
    assert "location" not in draft.slots
    card = draft.turns.filter(kind="card").last().text
    assert "截止：12月20日 18:00" in card and "考试：" not in card and "地点" not in card
    assert "事项：军事理论期末考试" in card, "行首的❗不进标题"
    _post(client, action="confirm")
    client.force_login(student_user)
    tasks = client.get(reverse("my-tasks")).content.decode()
    assert "我已完成" in tasks and "我会到场" not in tasks


def test_online_exam_ai_says_exam_still_task(client, two_classes, frozen, monkeypatch):
    class _Fake:
        def extract(self, request):
            return ExtractResult(intent="publish", items=[PublishItem(
                title="完成军事理论期末考试", audience_type="class", audience_label="",
                due_at=datetime(2026, 12, 20, 15, 59, tzinfo=UTC), evidence="军事理论期末考试",
                template="exam", location="学习通上观看学习视频的进度达到70%可开始期末",
            )])

    monkeypatch.setattr("apps.interpretation.providers.http_model.get_provider", lambda: _Fake())
    client.force_login(two_classes.user_a)
    _post(client, action="text", text=ONLINE_EXAM)
    draft = _draft(two_classes.user_a)
    assert draft.template == "homework"
    assert "location" not in draft.slots
    assert draft.status == AssistantDraft.STATUS_CONFIRMING


def test_offline_exam_unchanged(client, two_classes, frozen):
    client.force_login(two_classes.user_a)
    _post(client, action="thinking", value="off")
    _post(client, action="text", text="12月20日9:00在J3-223考试高数")
    draft = _draft(two_classes.user_a)
    assert draft.template == "exam"
    assert draft.slots["location"] == "J3-223"
