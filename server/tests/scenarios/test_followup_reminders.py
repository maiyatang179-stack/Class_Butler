"""第 7 批：手动催办与到点提醒的私聊投递、节流与版本级幂等。"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from apps.chat.models import DirectMessage
from apps.notices.models import Notice, NoticeRevision
from apps.workflows.followups import RemindError, remind_notice, send_due_reminders
from apps.workflows.publish_notice import PublishItem, publish_notice
from apps.workflows.revise_notice import revise_notice

pytestmark = pytest.mark.django_db

_NOW = datetime(2026, 11, 25, 9, 0, tzinfo=UTC)
_DUE = _NOW + timedelta(days=2)


@pytest.fixture
def frozen_now(monkeypatch):
    monkeypatch.setattr("django.utils.timezone.now", lambda: _NOW)
    return _NOW


@pytest.fixture
def notified(two_classes, django_user_model, frozen_now):
    """发一条带账号学生的通知：张一未完成、李二已完成、王三被移出名单。"""
    from apps.notices.models import Assignment
    from apps.roster.models import Membership

    room = two_classes.class_a
    zhang_user = django_user_model.objects.create_user("fu_zhang", password="pw")
    zhang = Membership.objects.get(classroom=room, student__student_no="S001").student
    zhang.web_user = zhang_user
    zhang.save(update_fields=["web_user"])
    li_user = django_user_model.objects.create_user("fu_li", password="pw")
    li = Membership.objects.get(classroom=room, student__student_no="S002").student
    li.web_user = li_user
    li.save(update_fields=["web_user"])

    notice = publish_notice(
        classroom=room, author=two_classes.user_a,
        item=PublishItem("交实训报告", "class", "", _DUE, 60, "交实训报告"),
    )
    Assignment.objects.filter(notice=notice, student=li).update(done_at=_NOW)
    wang = Membership.objects.get(classroom=room, student__student_no="S003").student
    Assignment.objects.filter(notice=notice, student=wang).update(revoked_at=_NOW)
    return notice, zhang_user


def test_remind_only_reaches_unfinished_students(notified, frozen_now):
    """催办只发给未完成且未被移出名单的学生，并写 nudged_at。"""
    notice, zhang_user = notified
    from apps.notices.models import Assignment

    sent = remind_notice(notice, "owner_a", None, now=_NOW)
    assert sent == 1, "只有张一（未完成且有账号）收到催办私聊"
    dm = DirectMessage.objects.get(kind="remind", notice=notice)
    assert dm.recipient == zhang_user
    assert dm.batch == 1, "手动催办批次从 1 起"
    assert dm.text == f"【物流一班｜{notice.short_code}】提醒：交实训报告还没完成，截止 11月27日 17:00。"
    assert dm.notice_revision == notice.current_revision
    assert Assignment.objects.get(notice=notice, student__student_no="S001").nudged_at == _NOW
    assert Assignment.objects.get(notice=notice, student__student_no="S002").nudged_at is None, (
        "已完成的学生不写 nudged_at"
    )


def test_remind_twice_within_30_minutes_rejected(notified, frozen_now):
    """连续催办两次，第二次被拦下。"""
    notice, _zhang = notified
    remind_notice(notice, "owner_a", None, now=_NOW)
    with pytest.raises(RemindError) as exc:
        remind_notice(notice, "owner_a", None, now=_NOW + timedelta(minutes=10))
    assert "刚催办过，请 30 分钟后再试" in exc.value.message
    assert DirectMessage.objects.filter(kind="remind", notice=notice).count() == 1


def test_remind_again_after_30_minutes_increments_batch(notified, frozen_now):
    """过了 30 分钟可以再催一次，batch 递增。"""
    notice, zhang_user = notified
    remind_notice(notice, "owner_a", None, now=_NOW)
    remind_notice(notice, "owner_a", None, now=_NOW + timedelta(minutes=31))
    dms = DirectMessage.objects.filter(kind="remind", notice=notice).order_by("batch")
    assert [d.batch for d in dms] == [1, 2]
    assert all(d.recipient == zhang_user for d in dms)


def test_due_reminder_sent_once_per_revision(notified, frozen_now):
    """到点提醒 batch=0 只发一次。"""
    notice, zhang_user = notified
    revision = notice.noticerevision_set.get(revision=1)
    remind_at = _NOW - timedelta(minutes=5)
    NoticeRevision.objects.filter(pk=revision.pk).update(remind_at=remind_at)

    assert send_due_reminders(now=_NOW) == 1
    assert send_due_reminders(now=_NOW + timedelta(minutes=1)) == 0, "同一版本只发一次"
    dm = DirectMessage.objects.get(kind="remind", notice=notice, batch=0)
    assert dm.recipient == zhang_user
    assert dm.notice_revision == 1


def test_due_reminder_resends_after_revision(notified, two_classes, frozen_now):
    """修订导致版本号变化后，新版本会再提醒。"""
    notice, zhang_user = notified
    NoticeRevision.objects.filter(notice=notice, revision=1).update(remind_at=_NOW - timedelta(minutes=5))
    assert send_due_reminders(now=_NOW) == 1

    revise_notice(
        notice_id=notice.id, actor="owner_a", actor_user=two_classes.user_a,
        changes={"due_at": _DUE + timedelta(days=1), "reason": "延期"},
        remind_before_minutes=60,
    )
    notice.refresh_from_db()
    new_revision = notice.noticerevision_set.get(revision=notice.current_revision)
    NoticeRevision.objects.filter(pk=new_revision.pk).update(remind_at=_NOW - timedelta(minutes=1))
    assert send_due_reminders(now=_NOW) == 1, "新版本会重新发到点提醒"
    dm = DirectMessage.objects.get(kind="remind", notice=notice, batch=0, notice_revision=2)
    assert dm.recipient == zhang_user


def test_due_reminder_skips_cancelled_and_closed(notified, frozen_now):
    """已取消、已归档的通知不发到点提醒。"""
    notice, _zhang = notified
    NoticeRevision.objects.filter(notice=notice, revision=1).update(remind_at=_NOW - timedelta(minutes=5))
    for status in ("cancelled", "closed"):
        Notice.objects.filter(pk=notice.pk).update(status=status)
        assert send_due_reminders(now=_NOW) == 0, f"{status} 的通知不发到点提醒"
        assert not DirectMessage.objects.filter(kind="remind", notice=notice, batch=0).exists()


def test_remind_inactive_notice_raises(notified, frozen_now):
    """已取消/归档的通知手动催办返回 409 文案。"""
    notice, _zhang = notified
    Notice.objects.filter(pk=notice.pk).update(status="cancelled")
    with pytest.raises(RemindError) as exc:
        remind_notice(notice, "owner_a", None, now=_NOW)
    assert "无法催办" in exc.value.message


@pytest.mark.parametrize("due_offset,remind_offset", [(-60, -120), (0, -60), (60, 1)])
def test_due_reminder_outside_window(notified, frozen_now, due_offset, remind_offset):
    notice, _ = notified
    NoticeRevision.objects.filter(notice=notice).update(
        due_at=_NOW + timedelta(minutes=due_offset),
        remind_at=_NOW + timedelta(minutes=remind_offset),
    )
    assert send_due_reminders(now=_NOW) == 0
    assert not DirectMessage.objects.filter(notice=notice, kind="remind").exists()


def test_due_reminder_excludes_candidates_in_one_query(notified, frozen_now, django_assert_num_queries):
    with django_assert_num_queries(1):
        assert send_due_reminders(now=_NOW) == 0


@pytest.mark.parametrize("command,action", [("延期到明天下午3点", "revise"), ("取消", "cancel"), ("催一下", "remind")])
def test_assistant_followup(notified, two_classes, frozen_now, command, action):
    from apps.workflows.assistant_flow import confirm, handle_text, start_or_resume
    notice, _ = notified
    draft = handle_text(start_or_resume(two_classes.user_a), f"{notice.short_code} {command}", now=_NOW)
    assert draft.intent == "followup"
    assert draft.status == "confirming"
    confirm(draft, two_classes.user_a, now=_NOW)
    notice.refresh_from_db()
    if action == "revise":
        assert notice.current_revision == 2
    elif action == "cancel":
        assert notice.status == "cancelled"
    else:
        assert DirectMessage.objects.filter(notice=notice, kind="remind").exists()



def test_assistant_followup_retry_and_throttle(notified, two_classes, frozen_now):
    from apps.workflows.assistant_flow import FlowError, confirm, discard, handle_text, start_or_resume
    notice, _ = notified
    draft = handle_text(start_or_resume(two_classes.user_a), f"{notice.short_code} 延期到不知道", now=_NOW)
    assert draft.asking == "due_at"
    draft = handle_text(draft, "明天下午3点", now=_NOW)
    assert draft.status == "confirming"
    discard(draft)
    remind_notice(notice, "owner_a", two_classes.user_a, now=_NOW)
    draft = handle_text(start_or_resume(two_classes.user_a), f"提醒 {notice.short_code}", now=_NOW)
    with pytest.raises(FlowError, match="刚催办过"):
        confirm(draft, two_classes.user_a, now=_NOW)


def test_assistant_followup_permissions(notified, two_classes, frozen_now, django_user_model):
    from apps.roster.models import ClassRole
    from apps.workflows.assistant_flow import FlowError, discard, handle_text, start_or_resume
    notice, _ = notified
    monitor = django_user_model.objects.create_user("followup_monitor")
    ClassRole.objects.create(classroom=two_classes.class_a, web_user=monitor, role="monitor")
    for user, commands in [(monitor, ["取消", "延期到明天15点"]), (two_classes.user_b, ["提醒", "取消"])]:
        for command in commands:
            draft = start_or_resume(user)
            with pytest.raises(FlowError, match="学委不能" if user == monitor else "没有找到这条通知"):
                handle_text(draft, f"{command} {notice.short_code}", now=_NOW)
            discard(draft)
    draft = handle_text(start_or_resume(monitor), f"提醒 {notice.short_code}", now=_NOW)
    assert draft.status == "confirming"


@pytest.mark.parametrize("text,action", [
    ("取消CW-013", "cancel"), ("催一下CW-013", "remind"),
    ("CW-013延期到周五18点", "revise"), ("把CW-013改到明天下午3点", "revise"),
    ("CW-013 延期到周五18点，提前2小时提醒", "revise"),
    ("CW-013周五18点，提醒", "remind"),
    ("取消 CW-013 明天的集合", "cancel"),
    ("催一下 CW-013，周五就截止了", "remind"),
    ("CW-013周五18点", "revise"),
])
def test_followup_command_without_spaces(text, action, frozen_now):
    from apps.workflows.assistant_flow import _followup_command
    assert _followup_command(text, _NOW) == ("CW-013", action)


@pytest.mark.parametrize("proceed", [False, True])
@pytest.mark.parametrize("status", ["collecting", "confirming"])
def test_followup_preserves_publish_draft(notified, two_classes, frozen_now, proceed, status):
    from apps.workflows.assistant_flow import answer_choice, handle_text, start_or_resume
    notice, _ = notified
    draft = start_or_resume(two_classes.user_a)
    draft.template = "homework"
    draft.slots = {"title": "原来的通知"}
    draft.status = status
    draft.save()
    draft = handle_text(draft, f"取消{notice.short_code}", now=_NOW)
    assert draft.slots["title"] == "原来的通知"
    assert draft.asking == "followup_switch"
    invalid = answer_choice(draft, "伪造选项", now=_NOW)
    assert invalid.asking == "followup_switch"
    result = answer_choice(draft, "放弃草稿并继续" if proceed else "先不处理", now=_NOW)
    if proceed:
        assert result.intent == "followup"
        assert result.status == "confirming"
        draft.refresh_from_db()
        assert draft.status == "discarded"
    else:
        assert result.intent == "publish"
        assert result.slots["title"] == "原来的通知"
        assert "pending_followup" not in result.slots



def test_supplement_new_member(notified, two_classes, frozen_now, django_user_model, client):
    from django.urls import reverse

    from apps.roster.models import Membership, Student
    from apps.workflows.class_actions import missing_recipients
    notice, _ = notified
    user = django_user_model.objects.create_user("new_member")
    student = Student.objects.create(student_no="NEW01", name="新同学", web_user=user)
    Membership.objects.create(classroom=notice.classroom, student=student)
    client.force_login(two_classes.user_a)
    detail = reverse("console-notice-detail", args=[notice.classroom_id, notice.short_code])
    assert "补发给 2 位新同学" in client.get(detail).content.decode()
    response = client.post(reverse("console-notice-action", args=[notice.classroom_id, notice.short_code]), {"action": "add_recipients"})
    assert response.status_code == 302
    assert notice.assignment_set.filter(student=student).exists()
    assert DirectMessage.objects.filter(notice=notice, recipient=user, kind="new").count() == 1
    assert not missing_recipients(notice).exists()
    assert "补发给" not in client.get(detail).content.decode()


@pytest.mark.parametrize("template", ["gathering", "exam"])
def test_attendance_receipt(notified, frozen_now, template):
    from django.template.loader import render_to_string
    notice, _ = notified
    notice.template = template
    notice.save()
    assignment = notice.assignment_set.get(student__student_no="S001")
    from apps.workflows.notice_templates import done_label, done_state
    assignment.done_label = done_label(template)
    assignment.done_state = done_state(template)
    for name, context in [("receipt", {"task": assignment}), ("task_list", {"rows": [assignment]})]:
        assert "我会到场" in render_to_string(f"console/{name}.html", context)


def test_progress_second_pass_does_not_write(notified, two_classes, frozen_now):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    from apps.chat.models import ChatMessage
    from apps.console.assistant import update_followups
    notice, _ = notified
    ChatMessage.objects.create(classroom=notice.classroom, author=two_classes.user_a, notice=notice, text="通知", request_id=uuid.uuid4())
    update_followups()
    with CaptureQueriesContext(connection) as queries:
        update_followups()
    assert not any(q["sql"].lstrip().upper().startswith(("UPDATE", "INSERT", "DELETE")) for q in queries)



def test_resend_restores_revoked_assignment(notified, frozen_now):
    from apps.workflows.class_actions import missing_recipients, send_to_new_members
    notice, _ = notified
    assignment = notice.assignment_set.get(student__student_no="S003")
    original_pk = assignment.pk
    count = notice.assignment_set.count()
    assert missing_recipients(notice).filter(student=assignment.student).exists()
    send_to_new_members(notice, "teacher")
    assignment.refresh_from_db()
    assert assignment.pk == original_pk and assignment.revoked_at is None
    assert notice.assignment_set.count() == count
    assert not missing_recipients(notice).exists()

def _rejoined(notified, django_user_model):
    """移出后又恢复的王三（补建 web_user），返回 (notice, 王三用户, assignment)。"""
    from apps.roster.models import Membership

    notice, _ = notified
    room = notice.classroom
    wang_user = django_user_model.objects.create_user("fu_wang", password="pw")
    wang = Membership.objects.get(classroom=room, student__student_no="S003").student
    wang.web_user = wang_user
    wang.save(update_fields=["web_user"])
    assignment = notice.assignment_set.get(student=wang)
    return notice, wang_user, assignment


def test_rejoined_member_gets_change_message(notified, frozen_now, django_user_model):
    from apps.workflows.class_actions import send_to_new_members

    notice, wang_user, _ = _rejoined(notified, django_user_model)
    send_to_new_members(notice, "teacher")
    dm = DirectMessage.objects.get(recipient=wang_user, kind="change", notice=notice)
    assert "你已重新加入「交实训报告」，截止" in dm.text
    assert dm.batch == 0, "第一次恢复使用没用过的编号 0"
    assert dm.notice_revision == notice.current_revision
    assert not DirectMessage.objects.filter(recipient=wang_user, kind="new", notice=notice).exists(), (
        "恢复者不再补发 new 私聊"
    )


def test_rejoin_does_not_affect_new_member_delivery(notified, frozen_now, django_user_model):
    from apps.roster.models import Membership, Student
    from apps.workflows.class_actions import send_to_new_members

    notice, wang_user, _ = _rejoined(notified, django_user_model)
    new_user = django_user_model.objects.create_user("fu_new")
    student = Student.objects.create(student_no="NEW02", name="再入班同学", web_user=new_user)
    Membership.objects.create(classroom=notice.classroom, student=student)
    send_to_new_members(notice, "teacher")
    assert DirectMessage.objects.filter(recipient=new_user, kind="new", notice=notice).count() == 1
    assert DirectMessage.objects.filter(recipient=wang_user, kind="change", notice=notice).count() == 1


def test_rejoin_after_revision_uses_next_batch(notified, two_classes, frozen_now, django_user_model):
    from apps.workflows.class_actions import send_to_new_members

    notice, wang_user, _ = _rejoined(notified, django_user_model)
    revise_notice(
        notice_id=notice.id, actor="owner_a", actor_user=two_classes.user_a,
        changes={"due_at": _DUE + timedelta(days=1), "reason": "延期"},
    )
    notice.refresh_from_db()
    notice.assignment_set.filter(student__web_user=wang_user).update(revoked_at=_NOW)
    send_to_new_members(notice, "teacher")
    dm = DirectMessage.objects.filter(recipient=wang_user, kind="change", notice=notice).order_by(
        "notice_revision", "batch"
    ).last()
    assert dm.notice_revision == notice.current_revision, "恢复私聊挂当前版本"
    earlier = DirectMessage.objects.filter(
        recipient=wang_user, kind="change", notice=notice
    ).exclude(pk=dm.pk)
    used = {(d.notice_revision, d.batch) for d in earlier}
    assert (dm.notice_revision, dm.batch) not in used, "batch 用下一个没有用过的编号"


def test_rejoin_is_idempotent_on_repeat(notified, frozen_now, django_user_model):
    from apps.workflows.class_actions import send_to_new_members

    notice, wang_user, _ = _rejoined(notified, django_user_model)
    send_to_new_members(notice, "teacher")
    count = DirectMessage.objects.filter(recipient=wang_user, notice=notice).count()
    send_to_new_members(notice, "teacher")
    assert DirectMessage.objects.filter(recipient=wang_user, notice=notice).count() == count


def test_rejoin_skips_member_without_web_user(notified, frozen_now):
    from apps.workflows.class_actions import send_to_new_members

    notice, _ = notified
    send_to_new_members(notice, "teacher")
    wang_assignment = notice.assignment_set.get(student__student_no="S003")
    assert not DirectMessage.objects.filter(assignment=wang_assignment).exists(), (
        "无账号的恢复者不发私聊、不抛异常"
    )


def test_followup_card_has_no_extra_space(notified, two_classes, frozen_now):
    from apps.chat.models import AssistantTurn
    from apps.workflows.assistant_flow import handle_text, start_or_resume

    notice, _ = notified
    draft = handle_text(
        start_or_resume(two_classes.user_a),
        f"{notice.short_code} 延期到明天下午3点",
        now=_NOW,
    )
    card = draft.turns.filter(kind=AssistantTurn.KIND_CARD).last()
    assert card is not None
    assert "」的截止时间从" in card.text, "「」」和“的”之间不应有空格"
    assert "」 的" not in card.text
