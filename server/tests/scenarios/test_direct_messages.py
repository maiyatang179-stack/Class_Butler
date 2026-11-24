"""群消息模型迁入 chat 应用与班务助手私聊的行为测试。"""

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from apps.chat.models import KIND_CHOICES, ChatMessage, DirectMessage
from apps.notices.models import Assignment, Notice
from apps.roster.models import Membership
from apps.workflows.direct_messages import notify_students
from apps.workflows.publish_notice import PublishItem, publish_notice
from apps.workflows.revise_notice import revise_notice

pytestmark = pytest.mark.django_db

_DUE = datetime(2026, 11, 26, 18, 0, tzinfo=ZoneInfo("Asia/Shanghai"))


def test_chatmessage_keeps_original_table(two_classes):
    assert ChatMessage._meta.db_table == "console_chatmessage"


def test_notice_reverse_relation_kept(two_classes):
    field = Notice._meta.get_field("chatmessage")
    assert field.related_model is ChatMessage


def _assignment(two_classes):
    membership = Membership.objects.filter(classroom=two_classes.class_a).first()
    notice = Notice.objects.create(
        classroom=two_classes.class_a, short_code="WL-001", current_revision=1
    )
    return Assignment.objects.create(
        notice=notice, student=membership.student, classroom=two_classes.class_a
    )


def test_directmessage_fields_and_choices(two_classes):
    assert dict(KIND_CHOICES).keys() == {"new", "change", "cancel", "remind"}
    assert DirectMessage._meta.get_field("notice").null
    assert DirectMessage._meta.get_field("assignment").null
    assert DirectMessage._meta.get_field("read_at").null
    index_fields = [idx.fields for idx in DirectMessage._meta.indexes]
    assert ["recipient", "-created_at"] in index_fields
    constraint_names = {c.name for c in DirectMessage._meta.constraints}
    assert "uniq_direct_message_delivery" in constraint_names


def test_directmessage_delivery_unique_via_get_or_create(two_classes):
    assignment = _assignment(two_classes)
    DirectMessage.objects.get_or_create(
        assignment=assignment,
        kind="new",
        notice_revision=1,
        defaults={
            "recipient": two_classes.user_a,
            "classroom": two_classes.class_a,
            "notice": assignment.notice,
            "text": "第一条",
        },
    )
    _, created = DirectMessage.objects.get_or_create(
        assignment=assignment,
        kind="new",
        notice_revision=1,
        defaults={
            "recipient": two_classes.user_a,
            "classroom": two_classes.class_a,
            "notice": assignment.notice,
            "text": "第二条",
        },
    )
    assert not created
    assert DirectMessage.objects.count() == 1


def test_directmessage_ordering_oldest_first(two_classes):
    assignment = _assignment(two_classes)
    first = DirectMessage.objects.create(
        recipient=two_classes.user_a,
        classroom=two_classes.class_a,
        notice=assignment.notice,
        assignment=assignment,
        kind="new",
        text="旧",
    )
    second = DirectMessage.objects.create(
        recipient=two_classes.user_a,
        classroom=two_classes.class_a,
        notice=assignment.notice,
        assignment=assignment,
        kind="change",
        text="新",
    )
    ordered = list(DirectMessage.objects.order_by("created_at"))
    assert ordered == [first, second]
    assert DirectMessage.objects.order_by("-created_at").first() == second

@pytest.fixture
def class_a_students(two_classes, django_user_model):
    """给物流一班前两名学生绑定网站账号，第三名保持无账号。"""
    memberships = list(Membership.objects.filter(classroom=two_classes.class_a).select_related("student"))
    assert len(memberships) >= 3
    with_account = []
    for membership in memberships[:2]:
        user = django_user_model.objects.create_user(f"stu_{membership.student.student_no}", password="pw")
        membership.student.web_user = user
        membership.student.save(update_fields=["web_user"])
        with_account.append(membership)
    no_account = memberships[2]
    return with_account, no_account


def _publish(two_classes, title="提交实训报告", due_at=_DUE):
    return publish_notice(
        classroom=two_classes.class_a,
        author=two_classes.user_a,
        item=PublishItem(
            title=title,
            audience_type="class",
            audience_label="",
            due_at=due_at,
            remind_before_minutes=None,
            evidence=title,
        ),
    )


def test_publish_sends_new_to_students_with_accounts(two_classes, class_a_students):
    with_account, no_account = class_a_students
    notice = _publish(two_classes)
    for membership in with_account:
        assert DirectMessage.objects.filter(
            recipient=membership.student.web_user, kind="new", notice=notice, notice_revision=1
        ).count() == 1
    assert not DirectMessage.objects.filter(
        recipient=no_account.student.web_user, notice=notice
    ).exists()


def test_notify_students_idempotent(two_classes, class_a_students):
    notice = _publish(two_classes)
    assert DirectMessage.objects.count() == 2
    report = notify_students(notice=notice, kind="new")
    assert report.sent == 0
    assert DirectMessage.objects.count() == 2


def test_new_message_text(two_classes, class_a_students):
    _publish(two_classes)
    message = DirectMessage.objects.filter(kind="new").first()
    assert message.text == "【物流一班｜WL-001】提交实训报告，截止 11月26日 18:00。\nowner_a发布"


def test_revise_sends_change_only_to_pending_students(two_classes, class_a_students):
    with_account, _ = class_a_students
    notice = _publish(two_classes)
    finished = Assignment.objects.get(notice=notice, student=with_account[0].student)
    finished.done_at = _DUE
    finished.save(update_fields=["done_at"])

    new_due = datetime(2026, 11, 28, 18, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
    revise_notice(
        notice_id=notice.id,
        actor=two_classes.user_a.username,
        actor_user=two_classes.user_a,
        changes={"due_at": new_due},
    )

    assert not DirectMessage.objects.filter(assignment=finished, kind="change").exists()
    pending_dm = DirectMessage.objects.filter(kind="change").get(assignment__student=with_account[1].student)
    assert pending_dm.notice_revision == 2
    assert pending_dm.text == "【物流一班｜WL-001】通知已修改：截止时间改为 11月28日 18:00。"


def test_revise_title_and_due_change_text(two_classes, class_a_students):
    notice = _publish(two_classes)
    new_due = datetime(2026, 11, 28, 18, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
    revise_notice(
        notice_id=notice.id,
        actor=two_classes.user_a.username,
        actor_user=two_classes.user_a,
        changes={"title": "提交实验报告", "due_at": new_due},
    )
    message = DirectMessage.objects.filter(kind="change").first()
    assert message.text == "【物流一班｜WL-001】通知已修改：事项改为「提交实验报告」；截止时间改为 11月28日 18:00。"


def test_revise_appends_group_system_message(two_classes, class_a_students):
    notice = _publish(two_classes)
    before = ChatMessage.objects.filter(classroom=two_classes.class_a).count()
    revise_notice(
        notice_id=notice.id,
        actor=two_classes.user_a.username,
        actor_user=two_classes.user_a,
        changes={"title": "提交实验报告"},
    )
    system = ChatMessage.objects.filter(classroom=two_classes.class_a).order_by("-id").first()
    assert ChatMessage.objects.filter(classroom=two_classes.class_a).count() == before + 1
    assert system.author == two_classes.user_a
    assert system.is_request is False
    assert system.notice is None
    assert system.text == "【物流一班｜WL-001】通知已修改：事项改为「提交实验报告」。"


def test_revise_remind_only_sends_no_private_or_group_message(two_classes, class_a_students):
    notice = _publish(two_classes)
    dm_before = DirectMessage.objects.count()
    chat_before = ChatMessage.objects.filter(classroom=two_classes.class_a).count()
    revise_notice(
        notice_id=notice.id,
        actor=two_classes.user_a.username,
        actor_user=two_classes.user_a,
        changes={},
        remind_before_minutes=30,
    )
    notice.refresh_from_db()
    assert notice.current_revision == 2
    assert DirectMessage.objects.count() == dm_before
    assert ChatMessage.objects.filter(classroom=two_classes.class_a).count() == chat_before


def test_cancel_sends_cancel_only_to_pending_students(two_classes, class_a_students, django_user_model):
    from django.contrib.auth.models import User

    from apps.workflows.class_actions import cancel_notice as class_cancel_notice

    with_account, _ = class_a_students
    notice = _publish(two_classes)
    finished = Assignment.objects.get(notice=notice, student=with_account[0].student)
    finished.done_at = _DUE
    finished.save(update_fields=["done_at"])

    assert isinstance(two_classes.user_a, User)
    class_cancel_notice(notice, actor=two_classes.user_a.username, actor_user=two_classes.user_a)

    assert notice.status == "cancelled"
    assert not DirectMessage.objects.filter(assignment=finished, kind="cancel").exists()
    pending_dm = DirectMessage.objects.filter(kind="cancel").get(assignment__student=with_account[1].student)
    assert pending_dm.text == "【物流一班｜WL-001】通知已取消，不用再处理。"


def test_publish_atomic_when_delivery_fails(two_classes, class_a_students, monkeypatch):
    monkeypatch.setattr(
        "apps.workflows.publish_notice.notify_students",
        lambda **kwargs: (_ for _ in ()).throw(RuntimeError("投递失败")),
    )
    with pytest.raises(RuntimeError):
        _publish(two_classes)
    assert Notice.objects.count() == 0
    assert Assignment.objects.count() == 0
