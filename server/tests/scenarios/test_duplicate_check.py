"""5B 重复通知检查：卡片提示、仍要发布、confirm 复检、PublishError 兜底。"""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from apps.notices.models import Notice
from apps.roster.models import Membership, Student
from apps.workflows.assistant_flow import (
    FlowError,
    choose_template,
    confirm,
    handle_text,
    start_or_resume,
)
from apps.workflows.publish_notice import PublishError

pytestmark = pytest.mark.django_db

_NOW = datetime(2026, 11, 24, 9, 0, tzinfo=UTC)


@pytest.fixture
def frozen_now(monkeypatch):
    import django.utils.timezone as djtz

    monkeypatch.setattr(djtz, "now", lambda: _NOW)
    return _NOW


@pytest.fixture
def student_user(two_classes, django_user_model):
    user = django_user_model.objects.create_user("stu_dup", password="pw")
    student = Student.objects.create(student_no="S600", name="查重学生", web_user=user)
    Membership.objects.create(classroom=two_classes.class_a, student=student)
    return user


def _fill_and_confirm(draft, now):
    draft = handle_text(draft, "交实验报告", now)
    draft = handle_text(draft, "12月1日 18:00", now)
    assert draft.status == "confirming"
    return confirm(draft, draft.user, now=now)


def _publish_one(two_classes, now, title="交实验报告", code_seq=1):
    draft = start_or_resume(two_classes.user_a)
    draft = choose_template(draft, "homework", now)
    draft = handle_text(draft, title, now)
    draft = handle_text(draft, "12月1日 18:00", now)
    return confirm(draft, two_classes.user_a, now=now)


def test_duplicate_card_warns_and_second_publish(two_classes, frozen_now, student_user):
    """重复时卡片有提示；"仍要发布"后能发出第二条。"""
    first = _publish_one(two_classes, frozen_now)
    assert first is not None

    draft = start_or_resume(two_classes.user_a)
    draft = choose_template(draft, "homework", frozen_now)
    draft = handle_text(draft, "交实验报告", frozen_now)
    draft = handle_text(draft, "12月1日 18:00", frozen_now)
    assert draft.status == "confirming"
    card = draft.turns.filter(role="assistant", kind="card").last().text
    assert "⚠ 已有相同通知" in card
    assert first.notice.short_code in card
    assert "仍要发布" in card
    assert draft.slots.get("dup_warned") == first.notice.short_code

    second = confirm(draft, two_classes.user_a, now=frozen_now)
    assert second is not None, "已提示过的重复应放行（仍要发布）"
    assert Notice.objects.filter(classroom=two_classes.class_a, status="active").count() == 2


def test_new_duplicate_after_card_blocks_confirm(two_classes, frozen_now, student_user):
    """卡片生成之后才出现的重复，确认时被拦下并重新提示。"""
    draft = start_or_resume(two_classes.user_a)
    draft = choose_template(draft, "homework", frozen_now)
    draft = handle_text(draft, "交实验报告", frozen_now)
    draft = handle_text(draft, "12月1日 18:00", frozen_now)
    assert draft.status == "confirming"
    assert not draft.slots.get("dup_warned"), "此时班里还没有相同通知，卡片不带提示"

    # 卡片生成后别人（学委）直接发了同样的通知，绕开本用户的草稿
    from apps.workflows.publish_notice import PublishItem, publish_notice

    other_notice = publish_notice(
        classroom=two_classes.class_a,
        author=two_classes.teacher_a,
        item=PublishItem(
            title="交实验报告",
            audience_type="class",
            audience_label="",
            due_at=datetime(2026, 12, 1, 10, 0, tzinfo=ZoneInfo("UTC")),
            remind_before_minutes=None,
            evidence="交实验报告",
        ),
    )
    assert other_notice.status == Notice.STATUS_ACTIVE

    result = confirm(draft, two_classes.user_a, now=frozen_now)
    assert result is None, "卡片没提示过的新重复应拦下"
    assert Notice.objects.filter(classroom=two_classes.class_a, status="active").count() == 1

    draft.refresh_from_db()
    assert draft.status == "confirming", "草稿仍在待确认"
    card = draft.turns.filter(role="assistant", kind="card").last().text
    assert "⚠ 已有相同通知" in card, "应重新生成带提示的卡片"
    assert draft.slots.get("dup_warned") == other_notice.short_code

    again = confirm(draft, two_classes.user_a, now=frozen_now)
    assert again is not None, "重新提示后选择仍要发布应放行"
    assert Notice.objects.filter(classroom=two_classes.class_a, status="active").count() == 2


def test_publish_error_becomes_flow_error(two_classes, frozen_now, student_user, monkeypatch):
    """PublishError 不报 500，转成 FlowError 显示原因（原审查 B6）。"""
    draft = start_or_resume(two_classes.user_a)
    draft = choose_template(draft, "homework", frozen_now)
    draft = handle_text(draft, "交实验报告", frozen_now)
    draft = handle_text(draft, "12月1日 18:00", frozen_now)

    def _boom(**kwargs):
        raise PublishError("INVALID_AUDIENCE", "本班未找到该小组")

    monkeypatch.setattr("apps.workflows.assistant_flow.publish_notice", _boom)
    with pytest.raises(FlowError) as exc:
        confirm(draft, two_classes.user_a, now=frozen_now)
    assert exc.value.code == "PUBLISH_FAILED"
    assert "本班未找到该小组" in exc.value.message
    assert Notice.objects.count() == 0, "发布失败不得留半成品"


def test_publish_transaction_rolled_back_on_error(two_classes, frozen_now, student_user, monkeypatch):
    """发布失败时事务回滚：草稿仍是 confirming，可以重试。"""
    draft = start_or_resume(two_classes.user_a)
    draft = choose_template(draft, "homework", frozen_now)
    draft = handle_text(draft, "交实验报告", frozen_now)
    draft = handle_text(draft, "12月1日 18:00", frozen_now)

    calls = {"n": 0}

    def _flaky(**kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise PublishError("PUBLISH_FORBIDDEN", "发布人未在本班授权名单")
        return kwargs.get("item") and None

    monkeypatch.setattr("apps.workflows.assistant_flow.publish_notice", _flaky)
    with pytest.raises(FlowError):
        confirm(draft, two_classes.user_a, now=frozen_now)
    draft.refresh_from_db()
    assert draft.status == "confirming", "失败后草稿回到待确认可重试"


def test_no_duplicate_when_title_differs(two_classes, frozen_now, student_user):
    """标题或时间不同不算重复。"""
    _publish_one(two_classes, frozen_now, title="交实验报告")
    draft = start_or_resume(two_classes.user_a)
    draft = choose_template(draft, "homework", frozen_now)
    draft = handle_text(draft, "交调研报告", frozen_now)
    draft = handle_text(draft, "12月1日 18:00", frozen_now)
    assert draft.status == "confirming"
    card = draft.turns.filter(role="assistant", kind="card").last().text
    assert "⚠ 已有相同通知" not in card
    assert not draft.slots.get("dup_warned")
