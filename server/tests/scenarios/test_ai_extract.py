"""5B AI 提取：规则优先、AI 补缺、异常兜底、过去时间不采用（一律假模型）。

D-7：AI 结果由视图在事务外用 prefetch_ai 预取后传给 handle_text，
测试模拟视图行为（先 prefetch_ai 再 handle_text）。
"""

import logging
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from apps.chat.models import AssistantDraft
from apps.roster.models import ClassRole, Membership, Student
from apps.workflows.assistant_flow import (
    choose_template,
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
    user = django_user_model.objects.create_user("stu_ai", password="pw")
    student = Student.objects.create(student_no="S700", name="AI学生", web_user=user)
    Membership.objects.create(classroom=two_classes.class_a, student=student)
    return user


class _FakeProvider:
    """假模型：按预设返回 items，供注入 get_provider。"""

    def __init__(self, items=None):
        self.items = items or []

    def extract(self, request):
        from apps.interpretation.schemas import ExtractResult

        return ExtractResult(intent="publish", items=self.items, questions=[])


def _fake_item(title="提交实验记录", due="2026-12-01T18:00:00+08:00",
               remind=None, submit_method=None, location=None, evidence="提交"):
    from apps.interpretation.schemas import PublishItem as SchemaItem

    return SchemaItem(
        title=title, audience_type="class", audience_label="",
        due_at=datetime.fromisoformat(due), remind_before_minutes=remind,
        submission_method=submit_method, location=location, evidence=evidence,
    )


def _install(monkeypatch, provider):
    monkeypatch.setattr(
        "apps.interpretation.providers.http_model.get_provider", lambda: provider
    )


def _feed(user, text, now):
    """模拟视图行为：事务外预取 AI 结果，再传给 handle_text。"""
    ai_items = prefetch_ai(user, text, now)
    return ai_items


def test_ai_fills_fields_rules_missed(two_classes, frozen_now, monkeypatch):
    """AI 补出规则没提取到的字段（提交方式、提醒——规则从不提取这两项）。"""
    _install(monkeypatch, _FakeProvider([_fake_item(
        title="交材料", due="2026-12-01T18:00:00+08:00",
        remind=90, submit_method="学习通提交", evidence="交材料",
    )]))
    draft = start_or_resume(two_classes.user_a)
    ai_items = _feed(two_classes.user_a, "12月1日 18:00 前交材料", frozen_now)
    draft = handle_text(draft, "12月1日 18:00 前交材料", frozen_now, ai_items=ai_items)
    assert draft.slots.get("title") == "交材料", "规则与 AI 一致时事项照常提取"
    assert draft.slots.get("submit_method") == "学习通提交", "AI 补出规则不提取的提交方式"
    assert draft.slots.get("remind_before") == 90, "AI 补出规则不提取的提醒"
    assert draft.slots.get("ai_used") is True


def test_rules_win_when_conflict(two_classes, frozen_now, monkeypatch):
    """AI 与规则冲突时以规则为准（规则提取到的时间优先）。"""
    _install(monkeypatch, _FakeProvider([_fake_item(
        title="交报告", due="2026-12-20T10:00:00+08:00", evidence="交报告",
    )]))
    draft = start_or_resume(two_classes.user_a)
    text = "12月1日 18:00 前交报告"
    ai_items = _feed(two_classes.user_a, text, frozen_now)
    draft = handle_text(draft, text, frozen_now, ai_items=ai_items)
    due = datetime.fromisoformat(draft.slots["due_at"])
    local = due.astimezone(ZoneInfo("Asia/Shanghai"))
    assert (local.month, local.day) == (12, 1), "规则时间优先，AI 的 12月20日不采用"


def test_ai_exception_returns_empty_and_logs_warning(two_classes, frozen_now, monkeypatch, caplog):
    """D-8：AI 抛异常时 prefetch_ai 返回空列表，并记一条 warning 日志。"""
    class _Crash:
        def extract(self, request):
            raise RuntimeError("provider crashed")

    _install(monkeypatch, _Crash())
    draft = start_or_resume(two_classes.user_a)
    with caplog.at_level(logging.WARNING, logger="apps.workflows.assistant_flow"):
        ai_items = prefetch_ai(two_classes.user_a, "交实验报告", frozen_now)
    assert ai_items == [], "AI 异常时预取返回空列表"
    warnings = [r for r in caplog.records if r.levelname == "WARNING"]
    assert warnings, "AI 失败必须记 warning 日志"
    message = warnings[0].getMessage()
    assert str(two_classes.class_a.pk) in message, "日志要含班级 id"
    assert "RuntimeError" in message, "日志要含异常类型"
    assert "交实验报告" not in message, "日志不得记录原文"

    draft = handle_text(draft, "交实验报告", frozen_now, ai_items=ai_items)
    assert draft.asking == "due_at", "AI 异常时按规则流程照常追问时间"
    assert draft.slots.get("title") == "交实验报告"
    assert not draft.slots.get("ai_used")


def test_prefetch_ai_outside_transaction(two_classes, frozen_now, monkeypatch):
    """D-7：AI 调用不得新开数据库事务（嵌套深度与调用前相同）。

    pytest-django 会把测试包在测试事务里（in_atomic_block 恒为 True），
    因此用 savepoint 嵌套深度判断：prefetch_ai 及其调用链若使用
    transaction.atomic()，深度会增加。
    """
    from django.db import connection

    seen = {}
    start_or_resume(two_classes.user_a)
    depth_before = len(connection.savepoint_ids)

    class _AtomicProbe:
        def extract(self, request):
            seen["depth"] = len(connection.savepoint_ids)
            return _FakeProvider([_fake_item(title="交报告", evidence="交报告")]).extract(request)

    _install(monkeypatch, _AtomicProbe())
    prefetch_ai(two_classes.user_a, "交报告", frozen_now)
    assert seen.get("depth") == depth_before, (
        f"AI 调用不得新开数据库事务：调用前深度 {depth_before}，"
        f"调用时 {seen.get('depth')}（D-7：AI 请求期间不得占着写事务）"
    )


def test_ai_past_due_not_adopted(two_classes, frozen_now, monkeypatch):
    """AI 返回过去的时间时不采用（整体校验失败走逐项保留，时间不采用）。"""
    _install(monkeypatch, _FakeProvider([_fake_item(
        title="交报告", due="2026-01-01T10:00:00+08:00", evidence="交报告",
    )]))
    draft = start_or_resume(two_classes.user_a)
    text = "交报告"
    ai_items = _feed(two_classes.user_a, text, frozen_now)
    draft = handle_text(draft, text, frozen_now, ai_items=ai_items)
    assert not draft.slots.get("due_at"), "AI 的过去时间不采用"
    assert draft.asking == "due_at", "照常追问时间"
    assert draft.slots.get("title") == "交报告"


def test_no_ai_note_without_ai(two_classes, frozen_now, monkeypatch):
    """没用 AI 时卡片不写来源注记。"""
    from apps.interpretation.schemas import degraded_result

    class _Unready:
        def extract(self, request):
            return degraded_result("未配置解析模型")

    _install(monkeypatch, _Unready())
    draft = start_or_resume(two_classes.user_a)
    ai_items = _feed(two_classes.user_a, "交实验报告", frozen_now)
    assert ai_items == []
    draft = handle_text(draft, "交实验报告", frozen_now, ai_items=ai_items)
    draft = handle_text(draft, "12月1日 18:00", frozen_now)
    assert draft.status == "confirming"
    card = draft.turns.filter(role="assistant", kind="card").last().text
    assert "AI 识别" not in card


def test_answer_followup_does_not_call_ai(two_classes, frozen_now, monkeypatch):
    """回答追问时不调用 AI（草稿在追问中，prefetch_ai 直接返回空）。"""
    calls = {"n": 0}

    class _Counting:
        def extract(self, request):
            calls["n"] += 1
            return _FakeProvider([_fake_item(title="交实验报告", evidence="交实验报告")]).extract(request)

    _install(monkeypatch, _Counting())
    draft = start_or_resume(two_classes.user_a)
    draft = choose_template(draft, "homework", frozen_now)
    draft = handle_text(draft, "交实验报告", frozen_now)  # 追问时间
    ai_items = prefetch_ai(two_classes.user_a, "12月1日 18:00", frozen_now)
    assert ai_items == [], "追问中的草稿不触发 AI 预取"
    draft = handle_text(draft, "12月1日 18:00", frozen_now, ai_items=ai_items)  # 回答追问
    assert draft.status == "confirming"
    assert draft.slots["title"] == "交实验报告"
    assert calls["n"] == 0, "回答追问时不应调用 AI"

def test_prefetch_without_open_draft_single_class(two_classes, frozen_now, monkeypatch):
    """D-16：上一份草稿已发布、无进行中草稿时，只管一个班的老师第一句也预取 AI。"""
    calls = {"n": 0}

    class _Counting:
        def extract(self, request):
            calls["n"] += 1
            return _FakeProvider([_fake_item(
                title="交实验报告", due="2026-12-01T18:00:00+08:00", evidence="交实验报告",
            )]).extract(request)

    _install(monkeypatch, _Counting())
    draft = start_or_resume(two_classes.user_a)
    draft = choose_template(draft, "homework", frozen_now)
    draft = handle_text(draft, "交实验报告", frozen_now)
    draft = handle_text(draft, "12月1日 18:00", frozen_now)
    assert confirm(draft, two_classes.user_a, now=frozen_now) is not None
    assert not AssistantDraft.objects.filter(
        user=two_classes.user_a,
        status__in=[AssistantDraft.STATUS_COLLECTING, AssistantDraft.STATUS_CONFIRMING],
    ).exists(), "发布后没有进行中草稿"

    ai_items = prefetch_ai(two_classes.user_a, "交实验报告", frozen_now)
    assert calls["n"] >= 1, "无进行中草稿时第一句新通知也应调用 AI"
    assert ai_items, "预取应拿到假模型返回的事项"

    draft = start_or_resume(two_classes.user_a)
    draft = handle_text(draft, "交实验报告", frozen_now, ai_items=ai_items)
    assert draft.slots.get("ai_used") is True, "预取结果应在新草稿上生效"


def test_prefetch_without_open_draft_multi_class_skipped(two_classes, frozen_now, monkeypatch, django_user_model):
    """D-16：管多个班且无进行中草稿时不预取（之后本来就要先选班）。"""
    calls = {"n": 0}

    class _Counting:
        def extract(self, request):
            calls["n"] += 1
            return _FakeProvider([]).extract(request)

    _install(monkeypatch, _Counting())
    multi = django_user_model.objects.create_user("teacher_multi", password="pw")
    ClassRole.objects.create(classroom=two_classes.class_a, web_user=multi, role=ClassRole.ROLE_TEACHER)
    ClassRole.objects.create(classroom=two_classes.class_b, web_user=multi, role=ClassRole.ROLE_TEACHER)
    assert prefetch_ai(multi, "交实验报告", frozen_now) == []
    assert calls["n"] == 0, "管多个班时不应调用 AI"
