"""5B 一次发多个事项：AI 返回多项时逐个确认、放弃、过期时间追问。"""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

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


def _bind_accounts(classroom, exclude_nos: set = ()) -> list:
    """给班级名册学生批量绑定网站账号（跳过 exclude_nos 学号），返回用户列表。"""
    from django.contrib.auth.models import User

    users = []
    rows = Membership.objects.filter(
        classroom=classroom, active=True
    ).select_related("student")
    for row in rows:
        if row.student.student_no in exclude_nos:
            continue
        user = User.objects.create_user(
            f"macct_{row.student.student_no.lower()}", password="pw"
        )
        row.student.web_user = user
        row.student.save(update_fields=["web_user"])
        users.append(user)
    return users


def _schema_item(title, due, evidence, remind=None, submit_method=None, location=None):
    from apps.interpretation.schemas import PublishItem as SchemaItem

    return SchemaItem(
        title=title, audience_type="class", audience_label="",
        due_at=datetime.fromisoformat(due) if due else None,
        remind_before_minutes=remind,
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


def test_queue_items_use_own_template_and_ai_time(two_classes, frozen_now, student_user, monkeypatch):
    """D-9/D-10/D-12：两项各自按标题猜模板、时间以 AI 为准、新草稿带 ai_used。"""
    items = [
        _schema_item("交作业", "2026-11-27T18:00:00+08:00", "交作业"),  # 周五
        _schema_item("开班会", "2026-11-25T15:00:00+08:00", "开班会", location="教1-222"),
    ]
    _install_fake(monkeypatch, items)
    text = "周五交作业，明天下午3点到教1-222开班会"
    draft = start_or_resume(two_classes.user_a)
    draft = handle_text(draft, text, frozen_now, ai_items=prefetch_ai(two_classes.user_a, text, frozen_now))

    # 第 1 项：交作业模板，时间是周五 11-27（不是明天 15:00）
    assert draft.template == "homework", "第 1 项按自己的标题用交作业模板"
    due = datetime.fromisoformat(draft.slots["due_at"])
    local = due.astimezone(ZoneInfo("Asia/Shanghai"))
    assert (local.month, local.day, local.hour, local.minute) == (11, 27, 18, 0), \
        "第 1 项时间以 AI 为准（周五 18:00），不能是明天 15:00"
    assert draft.slots["title"] == "交作业"
    assert draft.slots.get("ai_used") is True

    r1 = confirm(draft, two_classes.user_a, now=frozen_now)
    assert r1 is not None

    # 第 2 项：开班会用集合模板，地点教1-222，卡片和私聊写“开始”
    draft2 = answer_choice(draft, "继续下一项", frozen_now)
    assert draft2.template == "gathering", "第 2 项按自己的标题用集合模板"
    assert draft2.slots["title"] == "开班会"
    assert draft2.slots["location"] == "教1-222"
    assert draft2.slots.get("ai_used") is True, "队列开出的草稿统一带 ai_used（D-12）"
    card = draft2.turns.filter(role="assistant", kind="card").last().text
    assert "开始：" in card, "集合卡片写“开始”"
    assert "地点：教1-222" in card
    assert "（部分内容由 AI 识别，请核对）" in card, "D-12：队列草稿卡片带 AI 注记"

    r2 = confirm(draft2, two_classes.user_a, now=frozen_now)
    assert r2 is not None
    revision = r2.notice.noticerevision_set.get(revision=1)
    assert revision.details["location"] == "教1-222"
    dm_text = r2.notice.direct_messages.filter(kind="new").first().text
    assert "开始" in dm_text, "私聊写“开始”"
    assert "地点：教1-222" in dm_text

def test_multi_items_skip_rules_and_past_time(two_classes, student_user, monkeypatch):
    """D-17：多项时跳过规则提取与“时间已过去”的提前返回，完全以 AI 为准。

    北京 10:00 输入“今天早上8点交作业，明天下午3点到教1-222开班会”：
    规则会解析到已过去的 8 点而提前追问、丢掉整个多事项结果；修复后
    直接建 2 项队列，第 1 项因时间已过追问时间。
    """
    morning = datetime(2026, 11, 24, 2, 0, tzinfo=UTC)  # 北京 10:00
    items = [
        _schema_item("交作业", "2026-11-24T08:00:00+08:00", "交作业"),
        _schema_item("开班会", "2026-11-25T15:00:00+08:00", "开班会", location="教1-222"),
    ]
    _install_fake(monkeypatch, items)
    text = "今天早上8点交作业，明天下午3点到教1-222开班会"
    draft = start_or_resume(two_classes.user_a)
    draft = handle_text(draft, text, morning, ai_items=prefetch_ai(two_classes.user_a, text, morning))

    texts = [t.text for t in draft.turns.filter(role="assistant")]
    assert "这个时间已经过去了，请重新输入" not in texts, "多项时不得因规则解析到过去时间而提前返回"
    assert draft.template == "homework", "第 1 项按 AI 标题用交作业模板"
    assert draft.asking == "due_at", "第 1 项时间已过被置空后正常追问时间"
    assert draft.slots["queue_total"] == 2
    assert len(draft.queue) == 1
    assert "教1-222" not in draft.slots.get("location", ""), "规则提取的地点（属第 2 项）不得混入第 1 项"

    draft = handle_text(draft, "明天18点", morning)
    assert draft.status == "confirming"
    assert confirm(draft, two_classes.user_a, now=morning) is not None

    draft2 = answer_choice(draft, "继续下一项", morning)
    assert draft2.template == "gathering", "第 2 项开班会用集合模板"
    assert draft2.slots["location"] == "教1-222"
    due = datetime.fromisoformat(draft2.slots["due_at"])
    local = due.astimezone(ZoneInfo("Asia/Shanghai"))
    assert (local.month, local.day, local.hour, local.minute) == (11, 25, 15, 0), \
        "第 2 项时间是明天 15:00"


def test_multi_items_first_lacking_due_asks_not_rule_time(two_classes, frozen_now, student_user, monkeypatch):
    """D-17：AI 第 1 项缺字段时，不得保留规则从整句提取的、属第 2 项的时间或地点。

    协议要求每项必有 due_at，“第 1 项没有时间”表现为时间已过被弃用；
    规则本可从整句解析出“明天下午3点”与“教1-222”（均属第 2 项），
    不得补给第 1 项。
    """

    items = [
        _schema_item("开班会", "2026-11-24T08:00:00+08:00", "开班会"),  # 已过（北京 8 点）
        _schema_item("交社会实践登记表", "2026-11-25T15:00:00+08:00",
                     "交社会实践登记表", location="教1-222"),
    ]
    _install_fake(monkeypatch, items)
    text = "明天下午3点到教1-222开班会，交社会实践登记表"
    draft = start_or_resume(two_classes.user_a)
    draft = handle_text(draft, text, frozen_now, ai_items=prefetch_ai(two_classes.user_a, text, frozen_now))

    assert draft.template == "gathering", "第 1 项按 AI 标题用集合模板"
    assert not draft.slots.get("due_at"), "第 1 项时间已过被弃用，不得采用整句规则时间"
    assert draft.asking == "due_at", "应追问第 1 项的时间"
    assert not draft.slots.get("location"), "规则提取的地点（属第 2 项）不得混入第 1 项"
    assert draft.slots["queue_total"] == 2
    assert len(draft.queue) == 1

def test_multi_item_publish_result_counts_assignments(
    two_classes, frozen_now, monkeypatch
):
    """多事项·全有账号：发布结果按待办人数计，且不出现无账号提示句。"""
    _bind_accounts(two_classes.class_a)
    _install_fake(monkeypatch, THREE_ITEMS())
    draft = start_or_resume(two_classes.user_a)
    draft = handle_text(
        draft, "交实验报告、交读书笔记、带身份证复印件", frozen_now,
        ai_items=prefetch_ai(
            two_classes.user_a, "交实验报告、交读书笔记、带身份证复印件", frozen_now
        ),
    )
    r1 = _confirm_current(draft, two_classes.user_a, frozen_now)
    assert r1.sent == 7
    pub = draft.turns.filter(role="assistant", kind="published").last()
    assert "已发布第 1 项，已发布给 7 位同学，并在物流一班群里发了通知。" in pub.text
    assert "还没有网站账号" not in pub.text


def test_multi_item_publish_result_notes_missing_accounts(
    two_classes, frozen_now, monkeypatch
):
    """多事项·有人没账号：前缀+主句+无账号提示+剩余项尾巴整段拼接。"""
    _bind_accounts(two_classes.class_a, exclude_nos={"007"})
    _install_fake(monkeypatch, THREE_ITEMS())
    draft = start_or_resume(two_classes.user_a)
    draft = handle_text(
        draft, "交实验报告、交读书笔记、带身份证复印件", frozen_now,
        ai_items=prefetch_ai(
            two_classes.user_a, "交实验报告、交读书笔记、带身份证复印件", frozen_now
        ),
    )
    r1 = _confirm_current(draft, two_classes.user_a, frozen_now)
    assert r1.sent == 7
    pub = draft.turns.filter(role="assistant", kind="published").last()
    assert (
        "已发布第 1 项，已发布给 7 位同学，并在物流一班群里发了通知。"
        "其中 1 位（陈小零）还没有网站账号，暂时收不到私聊。"
        "还有 2 项：交读书笔记、带身份证复印件" in pub.text
    )
