"""班务助手对话流程：猜模板、逐项追问、时间校验、确认发布。"""

from datetime import UTC, datetime

import pytest
from django.utils import timezone as djtz

from apps.chat.models import AssistantDraft, AssistantTurn, ChatMessage, DirectMessage
from apps.roster.models import Membership, Student
from apps.workflows.assistant_flow import (
    FlowError,
    choose_class,
    choose_template,
    confirm,
    discard,
    edit_field,
    handle_text,
    start_or_resume,
)

pytestmark = pytest.mark.django_db

_NOW = datetime(2026, 11, 23, 9, 0, 0, tzinfo=UTC)  # 周一 17:00 北京时间


@pytest.fixture
def frozen_now(monkeypatch):
    monkeypatch.setattr(djtz, "now", lambda: _NOW)
    return _NOW


@pytest.fixture
def student_user(two_classes, django_user_model):
    user = django_user_model.objects.create_user("stu_flow", password="pw")
    student = Student.objects.create(student_no="S300", name="流程学生", web_user=user)
    Membership.objects.create(classroom=two_classes.class_a, student=student)
    return user


def _start(two_classes, now):
    return start_or_resume(two_classes.user_a)


def _last_assistant_text(draft):
    return draft.turns.filter(role=AssistantTurn.ROLE_ASSISTANT).last().text


def _last_choices(draft):
    return draft.turns.filter(role=AssistantTurn.ROLE_ASSISTANT).last().choices


def test_start_or_resume_auto_selects_single_class(two_classes, frozen_now):
    draft = _start(two_classes, frozen_now)
    assert draft.classroom == two_classes.class_a
    assert draft.status == AssistantDraft.STATUS_COLLECTING
    draft2 = start_or_resume(two_classes.user_a)
    assert draft2.pk == draft.pk


def test_start_or_resume_keeps_class_for_multi_class_manager(two_classes, frozen_now):
    from apps.roster.models import ClassRole
    from apps.workflows.assistant_flow import start_or_resume as start

    both = two_classes.user_a
    ClassRole.objects.create(classroom=two_classes.class_b, web_user=both, role=ClassRole.ROLE_MONITOR)
    draft = start(both)
    assert draft.classroom is None
    greeting = draft.turns.filter(role=AssistantTurn.ROLE_ASSISTANT).first().text
    assert "先在右上角选一个班级" in greeting, "多班未选班时问候语应引导选班"


def test_handle_text_guesses_template_from_keywords(two_classes, frozen_now):
    draft = _start(two_classes, frozen_now)
    draft = handle_text(draft, "明天交作业", frozen_now)
    assert draft.template == "homework"
    draft2 = start_or_resume(two_classes.user_b)
    draft2 = handle_text(draft2, "填问卷", frozen_now)
    assert draft2.template == "signup"


def test_follow_ups_ask_one_field_at_a_time_in_order(two_classes, frozen_now):
    draft = _start(two_classes, frozen_now)
    draft = choose_template(draft, "homework", frozen_now)
    assert draft.asking == "title"
    draft = handle_text(draft, "提交实训报告", frozen_now)
    assert draft.asking == "due_at"
    assert _last_choices(draft) == ["今天 18:00", "明天 18:00", "本周五 18:00"]
    draft = handle_text(draft, "11月26日 18:00", frozen_now)
    assert draft.status == AssistantDraft.STATUS_CONFIRMING
    card = _last_assistant_text(draft)
    assert "事项：提交实训报告" in card
    assert "已按默认设置：提醒 = 截止前 2 小时" in card


def test_unparsable_time_asks_same_field_again(two_classes, frozen_now):
    draft = _start(two_classes, frozen_now)
    draft = choose_template(draft, "other", frozen_now)
    draft = handle_text(draft, "运动会", frozen_now)
    assert draft.asking == "due_at"
    draft = handle_text(draft, "尽快", frozen_now)
    assert draft.asking == "due_at"
    assert "没看懂这个时间" in _last_assistant_text(draft)


def test_past_time_is_rejected(two_classes, frozen_now):
    draft = _start(two_classes, frozen_now)
    draft = choose_template(draft, "other", frozen_now)
    draft = handle_text(draft, "运动会", frozen_now)
    draft = handle_text(draft, "11月1日 8:00", frozen_now)
    assert draft.status == AssistantDraft.STATUS_COLLECTING
    assert draft.asking == "due_at"
    assert "这个时间已经过去了" in _last_assistant_text(draft)


def test_edit_field_returns_to_collecting_for_one_field(two_classes, frozen_now):
    draft = _start(two_classes, frozen_now)
    draft = choose_template(draft, "homework", frozen_now)
    draft = handle_text(draft, "提交实训报告", frozen_now)
    draft = handle_text(draft, "11月26日 18:00", frozen_now)
    assert draft.status == AssistantDraft.STATUS_CONFIRMING
    draft = edit_field(draft, "due_at", frozen_now)
    assert draft.status == AssistantDraft.STATUS_COLLECTING
    assert draft.asking == "due_at"
    draft = handle_text(draft, "11月27日 18:00", frozen_now)
    assert draft.status == AssistantDraft.STATUS_CONFIRMING
    draft.refresh_from_db()
    assert draft.slots["due_at"].startswith("2026-11-27T")


def test_confirm_publishes_once(two_classes, frozen_now, student_user):
    from apps.notices.models import Notice

    draft = _start(two_classes, frozen_now)
    draft = choose_template(draft, "homework", frozen_now)
    draft = handle_text(draft, "提交实训报告", frozen_now)
    draft = handle_text(draft, "11月26日 18:00", frozen_now)
    result = confirm(draft, two_classes.user_a)
    again = confirm(draft, two_classes.user_a)
    assert again.notice == result.notice
    assert Notice.objects.count() == 1
    assert ChatMessage.objects.filter(notice=result.notice).count() == 1
    draft.refresh_from_db()
    assert draft.status == AssistantDraft.STATUS_PUBLISHED


def test_confirm_without_permission_fails(two_classes, frozen_now, student_user):
    from apps.notices.models import Notice

    draft = _start(two_classes, frozen_now)
    draft = choose_template(draft, "other", frozen_now)
    draft = handle_text(draft, "运动会", frozen_now)
    draft = handle_text(draft, "11月26日 18:00", frozen_now)
    with pytest.raises(FlowError) as exc:
        confirm(draft, two_classes.user_b)
    assert exc.value.code == "PUBLISH_FORBIDDEN"
    assert Notice.objects.count() == 0
    assert ChatMessage.objects.count() == 0


def test_full_gathering_flow_publishes_with_details(two_classes, frozen_now, student_user):
    draft = _start(two_classes, frozen_now)
    draft = handle_text(draft, "明晚8点到教1-222集合上课", frozen_now)
    assert draft.template == "gathering"
    assert draft.status == AssistantDraft.STATUS_CONFIRMING
    card = _last_assistant_text(draft)
    assert "事项：集合上课" in card
    assert "地点：教1-222" in card

    result = confirm(draft, two_classes.user_a)
    notice = result.notice
    assert notice.template == "gathering"
    revision = notice.noticerevision_set.get(revision=1)
    assert revision.details["location"] == "教1-222"

    group_message = ChatMessage.objects.get(classroom=two_classes.class_a, notice=notice)
    assert group_message.text == "发布了通知：集合上课"
    assert group_message.is_request is False

    dm = DirectMessage.objects.get(recipient=student_user, notice=notice, kind="new")
    assert "地点：教1-222" in dm.text
    assert result.sent == 1


def test_discard_marks_draft_discarded(two_classes, frozen_now):
    draft = _start(two_classes, frozen_now)
    draft = choose_template(draft, "other", frozen_now)
    draft = discard(draft)
    assert draft.status == AssistantDraft.STATUS_DISCARDED
    fresh = start_or_resume(two_classes.user_a)
    assert fresh.pk != draft.pk


def test_choose_class_rejects_user_without_permission(two_classes, frozen_now):
    draft = start_or_resume(two_classes.user_b)
    with pytest.raises(FlowError) as exc:
        choose_class(draft, two_classes.class_a)
    assert exc.value.code == "CHOOSE_CLASS_FORBIDDEN"



def test_reminder_before_past_dropped(two_classes, frozen_now, student_user):
    from datetime import timedelta

    draft = _start(two_classes, frozen_now)
    draft = choose_template(draft, "homework", frozen_now)
    draft = handle_text(draft, "提交实训报告", frozen_now)
    due = _NOW + timedelta(minutes=30)
    draft.slots["due_at"] = due.isoformat()
    draft.status = AssistantDraft.STATUS_CONFIRMING
    draft.save(update_fields=["slots", "status"])
    result = confirm(draft, two_classes.user_a)
    revision = result.notice.noticerevision_set.get(revision=1)
    assert revision.remind_at is None
