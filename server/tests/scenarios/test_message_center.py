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

def _make_messages(student_user, two_classes, count, frozen_now):
    """造 count 条私聊：用 frozen_now.advance 拉开 created_at，保证排序确定。"""
    for i in range(count):
        frozen_now.advance(minutes=1)
        DirectMessage.objects.create(
            recipient=student_user,
            classroom=two_classes.class_a,
            kind="new",
            notice_revision=1,
            batch=0,
            text=f"分页测试消息{i:03d}",
        )


def _card_count(body: str) -> int:
    return body.count('class="dm-card"')


def test_assistant_inbox_first_page_shows_30_with_earlier_link(
    two_classes, student_user, client, frozen_now
):
    _make_messages(student_user, two_classes, 35, frozen_now)
    client.force_login(student_user)
    body = client.get(reverse("assistant-inbox")).content.decode()
    assert _card_count(body) == 30, f"首页应恰好 30 条，实际 {_card_count(body)}"
    assert "查看更早消息" in body
    assert 'href="?page=2"' in body


def test_assistant_inbox_page2_shows_remaining_5(
    two_classes, student_user, client, frozen_now
):
    _make_messages(student_user, two_classes, 35, frozen_now)
    client.force_login(student_user)
    body = client.get(reverse("assistant-inbox") + "?page=2").content.decode()
    assert _card_count(body) == 5
    assert "查看更新消息" in body
    assert 'href="?page=1"' in body


def test_assistant_inbox_latest_message_at_bottom(
    two_classes, student_user, client, frozen_now
):
    _make_messages(student_user, two_classes, 35, frozen_now)
    client.force_login(student_user)
    body = client.get(reverse("assistant-inbox")).content.decode()
    feed = body.partition('<div id="feed">')[2]
    assert "分页测试消息034" in feed
    assert feed.rpartition("分页测试消息034")[2].count('class="dm-card"') == 0, (
        "最新的消息应显示在页面最下面"
    )


def test_assistant_inbox_marks_all_read_across_pages(
    two_classes, student_user, client, frozen_now
):
    _make_messages(student_user, two_classes, 35, frozen_now)
    client.force_login(student_user)
    resp = client.get(reverse("assistant-inbox"))
    assert resp.status_code == 200
    total = DirectMessage.objects.filter(recipient=student_user).count()
    read = DirectMessage.objects.filter(recipient=student_user, read_at__isnull=False).count()
    assert total == 35 and read == 35, "打开首页应把所有未读标已读（含第 2 页）"


def test_assistant_inbox_no_pagination_link_when_short(
    two_classes, student_user, client, frozen_now
):
    _make_messages(student_user, two_classes, 5, frozen_now)
    client.force_login(student_user)
    body = client.get(reverse("assistant-inbox")).content.decode()
    assert "查看更早消息" not in body
    assert "查看更新消息" not in body


def _playwright_available() -> bool:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return False
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            browser.close()
    except Exception:
        return False
    return True


_browser = pytest.mark.skipif(not _playwright_available(), reason="当前环境无法启动浏览器")


@_browser
def test_assistant_inbox_pagination_mobile(live_server, two_classes, student_user, frozen_now):
    from playwright.sync_api import sync_playwright

    _make_messages(student_user, two_classes, 35, frozen_now)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 390, "height": 844})
        page = ctx.new_page()
        page.goto(live_server.url + "/", wait_until="domcontentloaded")
        page.wait_for_selector('input[name="username"]', timeout=15000)
        page.fill('input[name="username"]', "stu_inbox")
        page.fill('input[name="password"]', "pw")
        page.click("form button")
        page.wait_for_load_state("domcontentloaded")
        page.goto(live_server.url + "/messages/assistant/", wait_until="domcontentloaded")
        page.wait_for_timeout(500)

        link = page.query_selector("a.page-link")
        assert link is not None and link.is_visible(), "顶部应有“查看更早消息”链接"
        assert "查看更早消息" in link.inner_text()
        overflow = page.evaluate(
            "() => document.documentElement.scrollWidth - window.innerWidth"
        )
        assert overflow == 0, f"私聊页不应有横向滚动，超出 {overflow}px"
        ctx.close()
        browser.close()
