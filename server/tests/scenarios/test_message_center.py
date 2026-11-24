"""消息中心：置顶班务助手、学生私聊页、回执 next 回跳。"""

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from django.urls import reverse

from apps.chat.models import DirectMessage
from apps.roster.models import AuditEvent, Membership, Student
from apps.workflows.publish_notice import PublishItem, publish_notice

pytestmark = pytest.mark.django_db

_DUE = datetime(2026, 11, 26, 18, 0, tzinfo=ZoneInfo("Asia/Shanghai"))


@pytest.fixture
def student_user(two_classes, django_user_model):
    user = django_user_model.objects.create_user("stu_inbox", password="pw")
    student = Student.objects.create(student_no="S200", name="私聊学生", web_user=user)
    Membership.objects.create(classroom=two_classes.class_a, student=student)
    return user


def _publish(two_classes, title="提交实训报告"):
    return publish_notice(
        classroom=two_classes.class_a,
        author=two_classes.user_a,
        item=PublishItem(
            title=title,
            audience_type="class",
            audience_label="",
            due_at=_DUE,
            remind_before_minutes=None,
            evidence=title,
        ),
    )


def test_chat_list_shows_assistant_row_for_member(two_classes, student_user, client):
    _publish(two_classes)
    client.force_login(student_user)
    resp = client.get(reverse("chat-list"))
    assert resp.status_code == 200
    body = resp.content.decode()
    assert "班务助手" in body
    assert "assistant-row" in body


def test_chat_list_hides_assistant_row_without_membership(two_classes, client):
    client.force_login(two_classes.user_a)
    resp = client.get(reverse("chat-list"))
    assert 'data-name="班务助手"' not in resp.content.decode()


def test_unread_badge_appears_then_clears(two_classes, student_user, client):
    _publish(two_classes)
    client.force_login(student_user)
    body = client.get(reverse("chat-list")).content.decode()
    assert '<span class="assistant-badge">1</span>' in body
    client.get(reverse("assistant-inbox"))
    body = client.get(reverse("chat-list")).content.decode()
    assert '<span class="assistant-badge">' not in body


def test_assistant_inbox_marks_all_read(two_classes, student_user, client):
    _publish(two_classes)
    client.force_login(student_user)
    resp = client.get(reverse("assistant-inbox"))
    assert resp.status_code == 200
    assert not DirectMessage.objects.filter(recipient=student_user, read_at__isnull=True).exists()


def test_assistant_inbox_renders_card(two_classes, student_user, client):
    notice = _publish(two_classes)
    client.force_login(student_user)
    body = client.get(reverse("assistant-inbox")).content.decode()
    assert "物流一班 · WL-001" in body
    assert "提交实训报告，截止 11月26日 18:00。" in body
    inbox_feed = body.partition('<div id="feed">')[2]
    assert "【物流一班｜WL-001】提交实训报告" not in inbox_feed, "正文第一行已显示班级与编号，不再重复前缀"
    assert "我已完成" in body
    assert notice.short_code in body


def test_cancel_notice_twice_is_idempotent(two_classes, student_user, client):
    from apps.workflows.class_actions import cancel_notice as class_cancel_notice

    notice = _publish(two_classes)
    assert class_cancel_notice(notice, actor=two_classes.user_a.username, actor_user=two_classes.user_a)
    dm_count = DirectMessage.objects.filter(notice=notice, kind="cancel").count()
    audit_count = AuditEvent.objects.filter(object_ref=notice.short_code, action="notice.cancel").count()
    assert class_cancel_notice(notice, actor=two_classes.user_a.username, actor_user=two_classes.user_a) is False
    assert DirectMessage.objects.filter(notice=notice, kind="cancel").count() == dm_count, "重复取消不得再发私聊"
    assert AuditEvent.objects.filter(object_ref=notice.short_code, action="notice.cancel").count() == audit_count


def test_cancel_view_returns_409_when_not_active(two_classes, student_user, client):
    notice = _publish(two_classes)
    client.force_login(two_classes.user_a)
    url = reverse("console-notice-action", args=[two_classes.class_a.pk, notice.short_code])
    resp = client.post(url, {"action": "cancel", "expected_revision": ""})
    assert resp.status_code == 302
    resp = client.post(url, {"action": "cancel", "expected_revision": ""})
    assert resp.status_code == 409, "重复取消应返回 409"
    assert "通知已取消或已归档" in resp.content.decode()


def test_student_cannot_see_others_messages(two_classes, student_user, client, django_user_model):
    from apps.workflows.revise_notice import revise_notice

    other = django_user_model.objects.create_user("stu_other", password="pw")
    other_student = Student.objects.create(student_no="S201", name="另一位学生", web_user=other)
    Membership.objects.create(classroom=two_classes.class_a, student=other_student)
    notice = _publish(two_classes)
    student_user.refresh_from_db()
    assignment = notice.assignment_set.get(student__web_user=student_user)
    assignment.done_at = _DUE
    assignment.save(update_fields=["done_at"])
    revise_notice(
        notice_id=notice.id,
        actor=two_classes.user_a.username,
        actor_user=two_classes.user_a,
        changes={"title": "仅未完成者可见的修订"},
    )
    change_text = "事项改为「仅未完成者可见的修订」"
    assert DirectMessage.objects.filter(recipient=other, kind="change").count() == 1
    assert not DirectMessage.objects.filter(recipient=student_user, kind="change").exists()
    client.force_login(student_user)
    body = client.get(reverse("assistant-inbox")).content.decode()
    inbox_feed = body.partition('<div id="feed">')[2]
    assert change_text not in inbox_feed
    client.force_login(other)
    body = client.get(reverse("assistant-inbox")).content.decode()
    assert change_text in body


def test_receipt_done_returns_to_next_page(two_classes, student_user, client):
    notice = _publish(two_classes)
    assignment = notice.assignment_set.get(student__web_user=student_user)
    client.force_login(student_user)
    resp = client.post(
        reverse("task-receipt", args=[assignment.pk]),
        {"action": "done", "next": "/messages/assistant/"},
    )
    assert resp.status_code == 302
    assert resp["Location"] == "/messages/assistant/"
    assignment.refresh_from_db()
    assert assignment.done_at is not None
    body = client.get(reverse("assistant-inbox")).content.decode()
    assert "已完成" in body
    assert "我已完成" not in body


def test_receipt_next_rejects_external_host(two_classes, student_user, client):
    notice = _publish(two_classes)
    assignment = notice.assignment_set.get(student__web_user=student_user)
    client.force_login(student_user)
    resp = client.post(
        reverse("task-receipt", args=[assignment.pk]),
        {"action": "ack", "next": "https://evil.example/"},
    )
    assert resp.status_code == 302
    assert resp["Location"] == reverse("my-tasks")
    resp = client.post(
        reverse("task-receipt", args=[assignment.pk]),
        {"action": "ack", "next": "//evil.example/"},
    )
    assert resp["Location"] == reverse("my-tasks")
    resp = client.post(reverse("task-receipt", args=[assignment.pk]), {"action": "ack"})
    assert resp["Location"] == reverse("my-tasks")


def test_cancelled_card_shows_grey_label(two_classes, student_user, client):
    from apps.workflows.class_actions import cancel_notice as class_cancel_notice

    notice = _publish(two_classes)
    class_cancel_notice(notice, actor=two_classes.user_a.username, actor_user=two_classes.user_a)
    client.force_login(student_user)
    body = client.get(reverse("assistant-inbox")).content.decode()
    assert "已取消" in body
    assert "我已完成" not in body


def test_archived_card_shows_archived_label(two_classes, student_user, client):
    from apps.notices.services import close_notice

    notice = _publish(two_classes)
    close_notice(notice, actor=two_classes.user_a.username)
    client.force_login(student_user)
    body = client.get(reverse("assistant-inbox")).content.decode()
    assert "已归档" in body
    assert "已取消" not in body


def test_revoked_assignment_card_hides_receipt_buttons(two_classes, student_user, client):
    notice = _publish(two_classes)
    assignment = notice.assignment_set.get(student__web_user=student_user)
    assignment.revoked_at = _DUE
    assignment.save(update_fields=["revoked_at"])
    client.force_login(student_user)
    body = client.get(reverse("assistant-inbox")).content.decode()
    assert "确认收到" not in body
    assert "我已完成" not in body
    assert "已不需要处理" in body
    assignment.done_at = _DUE
    assignment.save(update_fields=["done_at"])
    body = client.get(reverse("assistant-inbox")).content.decode()
    assert "已完成" not in body
    assert "已不需要处理" in body


def test_assistant_inbox_404_for_user_without_membership(two_classes, client):
    client.force_login(two_classes.user_a)
    resp = client.get(reverse("assistant-inbox"))
    assert resp.status_code == 404
