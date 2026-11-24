"""5B AI 提取：规则优先、AI 补缺、异常兜底、过去时间不采用（一律假模型）。"""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from apps.roster.models import Membership, Student
from apps.workflows.assistant_flow import choose_template, handle_text, start_or_resume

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

    def __init__(self, item):
        self.item = item

    def extract(self, request):
        from apps.interpretation.schemas import ExtractResult

        return ExtractResult(
            intent="publish" if self.item is not None else "unknown",
            items=[self.item] if self.item is not None else [],
            questions=[] if self.item is not None else ["请补充信息"],
        )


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


def test_ai_fills_fields_rules_missed(two_classes, frozen_now, monkeypatch):
    """AI 补出规则没提取到的字段（提交方式、提醒——规则从不提取这两项）。"""
    _install(monkeypatch, _FakeProvider(_fake_item(
        title="交材料", due="2026-12-01T18:00:00+08:00",
        remind=90, submit_method="学习通提交", evidence="交材料",
    )))
    draft = start_or_resume(two_classes.user_a)
    draft = handle_text(draft, "12月1日 18:00 前交材料", frozen_now)
    assert draft.slots.get("title") == "交材料", "规则与 AI 一致时事项照常提取"
    assert draft.slots.get("submit_method") == "学习通提交", "AI 补出规则不提取的提交方式"
    assert draft.slots.get("remind_before") == 90, "AI 补出规则不提取的提醒"
    assert draft.slots.get("ai_used") is True


def test_rules_win_when_conflict(two_classes, frozen_now, monkeypatch):
    """AI 与规则冲突时以规则为准（规则提取到的时间优先）。"""
    _install(monkeypatch, _FakeProvider(_fake_item(
        title="交报告", due="2026-12-20T10:00:00+08:00", evidence="交报告",
    )))
    draft = start_or_resume(two_classes.user_a)
    # 规则解析出 12月1日 18:00（本地），AI 给的是 12月20日
    draft = handle_text(draft, "12月1日 18:00 前交报告", frozen_now)
    due = datetime.fromisoformat(draft.slots["due_at"])
    local = due.astimezone(ZoneInfo("Asia/Shanghai"))
    assert (local.month, local.day) == (12, 1), "规则时间优先，AI 的 12月20日不采用"


def test_ai_exception_falls_back_to_rules(two_classes, frozen_now, monkeypatch):
    """AI 抛异常时照常追问，不报错。"""
    class _Crash:
        def extract(self, request):
            raise RuntimeError("provider crashed")

    _install(monkeypatch, _Crash())
    draft = start_or_resume(two_classes.user_a)
    draft = handle_text(draft, "交实验报告", frozen_now)
    assert draft.asking == "due_at", "AI 异常时按规则流程照常追问时间"
    assert draft.slots.get("title") == "交实验报告"
    assert not draft.slots.get("ai_used")


def test_ai_past_due_not_adopted(two_classes, frozen_now, monkeypatch):
    """AI 返回过去的时间时不采用（validate_result 会拒绝，走降级）。"""
    _install(monkeypatch, _FakeProvider(_fake_item(
        title="交报告", due="2026-01-01T10:00:00+08:00", evidence="交报告",
    )))
    draft = start_or_resume(two_classes.user_a)
    draft = handle_text(draft, "交报告", frozen_now)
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
    draft = choose_template(draft, "homework", frozen_now)
    draft = handle_text(draft, "交实验报告", frozen_now)
    draft = handle_text(draft, "12月1日 18:00", frozen_now)
    assert draft.status == "confirming"
    card = draft.turns.filter(role="assistant", kind="card").last().text
    assert "AI 识别" not in card


def test_answer_followup_does_not_call_ai(two_classes, frozen_now, monkeypatch):
    """回答追问时不调用 AI（get_provider 抛错证明未被调用）。"""
    def _boom():
        raise AssertionError("回答追问时不应调用 AI")

    monkeypatch.setattr(
        "apps.interpretation.providers.http_model.get_provider", _boom
    )
    draft = start_or_resume(two_classes.user_a)
    draft = choose_template(draft, "homework", frozen_now)
    draft = handle_text(draft, "交实验报告", frozen_now)  # 追问时间
    draft = handle_text(draft, "12月1日 18:00", frozen_now)  # 回答追问
    assert draft.status == "confirming"
    assert draft.slots["title"] == "交实验报告"
