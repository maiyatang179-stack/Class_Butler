"""第 16 批：深度思考时把长通知的要点摘出来（活动时间、人数、加分等）。

要点只保留有据可查的行：数字和链接都必须来自原文。全部 mock 模型。
"""

import uuid
from datetime import UTC, datetime

import pytest
from django.urls import reverse

from apps.chat.models import AssistantDraft, DirectMessage
from apps.interpretation.schemas import ExtractResult, PublishItem
from apps.notices.models import NoticeRevision
from apps.roster.models import Membership, Student
from apps.workflows.notice_format import grounded_highlights

pytestmark = pytest.mark.django_db

_NOW = datetime(2026, 11, 24, 9, 0, tzinfo=UTC)

NOTICE = """各位班长：
        大家好，我是学生会成员。现在发布12月2日“学法明辨是非•用法守护日常”校园法律讲堂的活动招募。
        🕑活动时间：
         12月2日（下周三）
         下午15:00-16:30
        📍活动地点：
        J5-104报告厅
        1️⃣招募人数：30人
        2️⃣报名方式：填写下方表格，https://f.wps.cn/g/Bu9yYStL/  ，并扫码进群
        3️⃣报名截止时间：
        11月30日中午12:00
        ⚠️本次活动提供公假，完整参加活动赋思想政治分一分。"""

GOOD = ["活动时间：12月2日（周三）15:00-16:30", "招募人数：30人", "说明：提供公假，完整参加赋思想政治分1分"]


@pytest.fixture
def frozen(monkeypatch):
    import django.utils.timezone as djtz

    monkeypatch.setattr(djtz, "now", lambda: _NOW)
    return _NOW


@pytest.fixture
def student_user(two_classes, django_user_model):
    user = django_user_model.objects.create_user("stu_hl", password="pw")
    student = Student.objects.create(student_no="S400", name="要点学生", web_user=user)
    Membership.objects.create(classroom=two_classes.class_a, student=student)
    return user


def _post(client, **data):
    data["request_id"] = str(uuid.uuid4())
    return client.post("/assistant/", data)


@pytest.fixture
def notice_model(monkeypatch):
    class _Fake:
        def extract(self, request):
            return ExtractResult(intent="publish", items=[PublishItem(
                title="报名校园法律讲堂", audience_type="class", audience_label="",
                due_at=datetime(2026, 11, 30, 4, 0, tzinfo=UTC), evidence="报名截止时间",
                template="signup", link="https://f.wps.cn/g/Bu9yYStL/",
                location="J5-104报告厅", submission_method="填写表格并扫码进群",
                highlights=[*GOOD, "名额：50人", "详情见 https://evil.example.com/x"],
            )])

        def chat(self, request):
            return None

    monkeypatch.setattr("apps.interpretation.providers.http_model.get_provider", lambda: _Fake())


def test_grounded_highlights_keeps_only_facts_from_source():
    lines = [
        *GOOD,
        "名额：50人",                                # 原文没有 50
        "报名链接：https://evil.example.com/x",      # 原文没有这个链接
        "报名链接：https://f.wps.cn/g/Bu9yYStL/",   # 原文里的链接可以
        "招募人数：30人",                            # 重复
        "很" * 61,                                   # 太长
        "",
    ]
    assert grounded_highlights(lines, NOTICE) == [*GOOD, "报名链接：https://f.wps.cn/g/Bu9yYStL/"]


def test_grounded_highlights_limit_and_chinese_digit():
    assert grounded_highlights([f"第{n}点：说明" for n in range(1, 10)], "".join(f"第{c}点" for c in "一二三四五六七八九")) == [
        f"第{n}点：说明" for n in range(1, 7)]
    assert grounded_highlights(["加分：2分"], "加二分") == ["加分：2分"]
    assert grounded_highlights(["加分：3分"], "加二分") == []
    assert grounded_highlights(["名额：3人"], "招募人数：30人") == [], "3 不能借 30 通过"
    assert grounded_highlights(["加分：1分"], "发布一则通知") == [], "“一”不挨量词不算"
    assert grounded_highlights(["加分：1分"], "赋思想政治分一分") == ["加分：1分"]


def test_highlights_drop_repeated_location_and_link():
    lines = ["地点：J5-104报告厅", "报名：https://f.wps.cn/g/Bu9yYStL/", "招募人数：30人"]
    assert grounded_highlights(lines, NOTICE, exclude=("J5-104报告厅", "https://f.wps.cn/g/Bu9yYStL/")) == [
        "招募人数：30人"]


def test_many_highlights_do_not_break_extraction():
    item = PublishItem(title="t", audience_type="class", audience_label="", due_at=_NOW, evidence="t",
                       highlights=[f"第{n}点" for n in range(12)])
    assert len(item.highlights) == 12


def test_highlights_flow_card_feed_dm(client, two_classes, frozen, notice_model, student_user):
    client.force_login(two_classes.user_a)
    _post(client, action="text", text=NOTICE)
    draft = AssistantDraft.objects.filter(user=two_classes.user_a).order_by("-pk").first()
    assert draft.template == "signup"
    assert draft.status == AssistantDraft.STATUS_CONFIRMING
    assert draft.slots["highlights"] == GOOD, "编造的人数和链接被丢掉"
    assert draft.slots["location"] == "J5-104报告厅", "报名模板没有地点字段，AI 识别的地点也要保留"
    card = draft.turns.filter(kind="card").last().text
    assert "地点：J5-104报告厅" in card
    assert "要点（摘自原文，修改上面的字段不会改这里）：\n· 活动时间：12月2日（周三）15:00-16:30\n· 招募人数：30人" in card

    _post(client, action="confirm")
    revision = NoticeRevision.objects.get(notice__classroom=two_classes.class_a)
    assert revision.details["highlights"] == GOOD
    feed = client.get(reverse("class-chat", args=[two_classes.class_a.pk])).content.decode()
    assert '<ul class="nf-points">' in feed and "<li>招募人数：30人</li>" in feed

    dm = DirectMessage.objects.get(recipient=student_user, kind="new")
    assert "\n· 活动时间：12月2日（周三）15:00-16:30\n· 招募人数：30人\n" in dm.text
    assert "50人" not in dm.text and "evil" not in dm.text
