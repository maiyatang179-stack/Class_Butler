"""5B 一次发多个事项：AI 返回多项时逐个确认、放弃、过期时间追问。"""

from datetime import UTC, datetime

import pytest

from apps.notices.models import Notice
from apps.roster.models import Membership, Student
from apps.workflows.assistant_flow import (
    answer_choice,
    confirm,
    handle_text,
    prefetch_ai,
    start_or_resume,
)

pytestmark = pytest.mark.django_db

_NOW = datetime(2026, 11, 24, 9, 0, tzinfo=UTC)


@pytest.fixture
def frozen_now(monkeypatch):
    import django.utils.timezone as djtz

    monkeypatch.setattr(djtz, "now", lambda: _NOW)
    return _NOW


@pytest.fixture
def student_user(two_classes, django_user_model):
    user = django_user_model.objects.create_user("stu_multi", password="pw")
    student = Student.objects.create(student_no="S800", name="多事项学生", web_user=user)
    Membership.objects.create(classroom=two_classes.class_a, student=student)
    return user


def _schema_item(title, due, evidence, remind=None, submit_method=None, location=None):
    from apps.interpretation.schemas import PublishItem as SchemaItem

    return SchemaItem(
        title=title, audience_type="class", audience_label="",
        due_at=datetime.fromisoformat(due), remind_before_minutes=remind,
        submission_method=submit_method, location=location, evidence=evidence,
    )


def _install_fake(monkeypatch, items):
    from apps.interpretation.schemas import ExtractResult

    class _Fake:
        def extract(self, request):
            return ExtractResult(intent="publish", items=items, questions=[])

    monkeypatch.setattr(
        "apps.interpretation.providers.http_model.get_provider", lambda: _Fake()
    )


THREE_ITEMS = lambda: [  # noqa: E731
    _schema_item("交实验报告", "2026-12-01T18:00:00+08:00", "交实验报告", remind=60),
    _schema_item("交读书笔记", "2026-12-02T18:00:00+08:00", "交读书笔记"),
    _schema_item("带身份证复印件", "2026-12-03T09:00:00+08:00", "带身份证复印件"),
]


def _confirm_current(draft, user, now):
    return confirm(draft, user, now=now)


def test_three_items_confirmed_one_by_one(two_classes, frozen_now, student_user, monkeypatch):
    """假模型返回 3 项：逐个确认后发出 3 条通知。"""
    _install_fake(monkeypatch, THREE_ITEMS())
    draft = start_or_resume(two_classes.user_a)
    draft = handle_text(draft, "交实验报告、交读书笔记、带身份证复印件", frozen_now, ai_items=prefetch_ai(two_classes.user_a, "交实验报告、交读书笔记、带身份证复印件", frozen_now))

    assert draft.slots.get("queue_total") == 3
    assert len(draft.queue) == 2, "第 1 项进 slots，其余 2 项进 queue"
    assert draft.status == "confirming"
    card = draft.turns.filter(role="assistant", kind="card").last().text
    assert "第 1/3 项" in card

    r1 = _confirm_current(draft, two_classes.user_a, frozen_now)
    assert r1 is not None
    pub = draft.turns.filter(role="assistant", kind="published").last()
    assert "已发布第 1 项" in pub.text
    assert "还有 2 项" in pub.text
    assert "交读书笔记" in pub.text
    assert "带身份证复印件" in pub.text

    draft2 = answer_choice(draft, "继续下一项", frozen_now)
    assert draft2.pk != draft.pk, "继续下一项应开新草稿"
    assert draft2.slots["title"] == "交读书笔记"
    assert draft2.slots["queue_index"] == 2
    card2 = draft2.turns.filter(role="assistant", kind="card").last().text
    assert "第 2/3 项" in card2
    assert _confirm_current(draft2, two_classes.user_a, frozen_now) is not None

    draft3 = answer_choice(draft2, "继续下一项", frozen_now)
    assert draft3.slots["title"] == "带身份证复印件"
    assert _confirm_current(draft3, two_classes.user_a, frozen_now) is not None

    assert Notice.objects.filter(
        classroom=two_classes.class_a, status="active"
    ).count() == 3, "逐个确认后发出 3 条通知"


def test_stop_midway_publishes_only_first(two_classes, frozen_now, student_user, monkeypatch):
    """中途选"不用了"：只发第 1 条，不再发。"""
    _install_fake(monkeypatch, THREE_ITEMS())
    draft = start_or_resume(two_classes.user_a)
    draft = handle_text(draft, "交实验报告、交读书笔记、带身份证复印件", frozen_now, ai_items=prefetch_ai(two_classes.user_a, "交实验报告、交读书笔记、带身份证复印件", frozen_now))
    assert _confirm_current(draft, two_classes.user_a, frozen_now) is not None

    draft = answer_choice(draft, "不用了", frozen_now)
    assert Notice.objects.filter(
        classroom=two_classes.class_a, status="active"
    ).count() == 1, "选不用了之后不再发"

    # 之后再点"继续下一项"（过期选项）不应再发
    draft = answer_choice(draft, "继续下一项", frozen_now)
    assert Notice.objects.filter(
        classroom=two_classes.class_a, status="active"
    ).count() == 1
    last = draft.turns.filter(role="assistant").last().text
    assert "这个选项已过期" in last


def test_second_item_past_time_asks_due(two_classes, frozen_now, student_user, monkeypatch):
    """第 2 项的时间已经过去时，会追问时间。"""
    items = [
        _schema_item("交实验报告", "2026-12-01T18:00:00+08:00", "交实验报告"),
        _schema_item("交旧照片", "2026-01-10T10:00:00+08:00", "交旧照片"),
    ]
    _install_fake(monkeypatch, items)
    draft = start_or_resume(two_classes.user_a)
    draft = handle_text(draft, "交实验报告和交旧照片", frozen_now, ai_items=prefetch_ai(two_classes.user_a, "交实验报告和交旧照片", frozen_now))
    assert _confirm_current(draft, two_classes.user_a, frozen_now) is not None

    draft2 = answer_choice(draft, "继续下一项", frozen_now)
    assert draft2.slots["title"] == "交旧照片"
    assert not draft2.slots.get("due_at"), "过去的时间不采用"
    assert draft2.asking == "due_at", "应追问时间"
    assert Notice.objects.count() == 1, "第 2 项还没发布"


def test_more_than_five_items_capped(two_classes, frozen_now, student_user, monkeypatch):
    """超过 5 项：只处理前 5 项，提示其余分开发。"""
    items = [
        _schema_item(f"事项{i}", f"2026-12-{i:02d}T18:00:00+08:00", f"事项{i}")
        for i in range(1, 8)
    ]
    _install_fake(monkeypatch, items)
    draft = start_or_resume(two_classes.user_a)
    draft = handle_text(draft, "事项1、事项2、事项3、事项4、事项5、事项6、事项7", frozen_now, ai_items=prefetch_ai(two_classes.user_a, "事项1、事项2、事项3、事项4、事项5、事项6、事项7", frozen_now))
    assert draft.slots.get("queue_total") == 7
    assert len(draft.queue) == 4, "只保留前 5 项（第 1 项 + queue 4 项）"
    texts = [t.text for t in draft.turns.filter(role="assistant")]
    assert any("一次最多 5 项" in text for text in texts)
