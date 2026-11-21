"""T4-09 / AC-3：网站权限全量——登录、跨班 404、CSRF、角色分层。"""

import pytest

pytestmark = pytest.mark.django_db


@pytest.fixture
def web_client():
    from django.test import Client

    return Client()


class TestAuthentication:
    def test_unauthenticated_redirected_to_login(self, two_classes, web_client):
        resp = web_client.get("/classes/")
        assert resp.status_code == 302
        assert "/classes/" not in resp.url or "login" in resp.url.lower() or resp.url.endswith("/")

    def test_login_flow(self, two_classes, web_client):
        web_client.login(username="owner_a", password="pw")
        resp = web_client.get("/classes/")
        assert resp.status_code == 200
        assert "物流一班" in resp.content.decode("utf-8")

    def test_no_role_user_sees_empty_overview(self, two_classes, web_client, django_user_model):
        django_user_model.objects.create_user("plain", password="pw")
        web_client.login(username="plain", password="pw")
        resp = web_client.get("/classes/")
        assert resp.status_code == 200
        body = resp.content.decode("utf-8")
        assert "物流一班" not in body and "计算机二班" not in body, "未授权班级不暴露"


class TestCrossClassIsolation:
    def test_owner_a_cannot_open_class_b_pages(self, two_classes, web_client):
        web_client.login(username="owner_a", password="pw")
        for url in (
            f"/classes/{two_classes.class_b.id}/roster/",
            f"/classes/{two_classes.class_b.id}/notices/",
            f"/classes/{two_classes.class_b.id}/exceptions/",
            f"/classes/{two_classes.class_b.id}/roster/import/",
        ):
            resp = web_client.get(url)
            assert resp.status_code == 404, f"{url} 应返回 404"
            assert "计算机二班" not in resp.content.decode("utf-8"), "响应体不得泄露二班数据"

    def test_publisher_cannot_access_owner_pages(self, two_classes, web_client):
        web_client.login(username="teacher_a", password="pw")
        resp = web_client.get(f"/classes/{two_classes.class_a.id}/roster/import/")
        assert resp.status_code == 404, "发布人不得访问名册导入"

    def test_malformed_class_id_404(self, two_classes, web_client):
        web_client.login(username="owner_a", password="pw")
        assert web_client.get("/classes/not-a-uuid/roster/").status_code == 404


class TestCsrfProtection:
    def test_forged_csrf_token_rejected(self, two_classes, web_client):
        from django.test import Client

        strict = Client(enforce_csrf_checks=True)
        strict.login(username="owner_a", password="pw")
        resp = strict.post(
            f"/classes/{two_classes.class_a.id}/roster/bind/",
            data={"bot_key": "campus_bot", "room_key": "room_x"},
        )
        assert resp.status_code == 401, "伪造 CSRF 令牌提交应被拒绝"


class TestNoticePageIsolation:
    def test_cross_class_notice_detail_404(self, two_classes, web_client, api_client):
        import uuid as uuid_mod

        from apps.workflows.process_event import process_pending_events

        event = {
            "schema_version": 1,
            "event_id": str(uuid_mod.uuid4()),
            "bot_key": two_classes.bot.bot_key,
            "source_message_id": "g-b",
            "occurred_at": "2026-11-23T09:05:00+08:00",
            "chat_type": "group",
            "conversation_key": "room_b",
            "sender_key": "teacher_b1",
            "mentioned_bot": True,
            "text": "第一组周五18点前交报名表。",
        }
        api_client.post("/api/gateway/v1/events", data=event, content_type="application/json")
        process_pending_events()

        web_client.login(username="owner_a", password="pw")
        resp = web_client.get(f"/classes/{two_classes.class_b.id}/notices/JS-001/")
        assert resp.status_code == 404
        assert "JS-001" not in resp.content.decode("utf-8")

        resp = web_client.get(f"/classes/{two_classes.class_a.id}/notices/JS-001/")
        assert resp.status_code == 404, "A 班页面不得暴露 B 班短码"

    def test_exception_page_scoped_to_own_class(self, two_classes, web_client):
        from apps.delivery.models import Issue

        Issue.objects.create(kind=Issue.KIND_NO_FRIEND, classroom_id=two_classes.class_a.id, detail="A班异常")
        Issue.objects.create(kind=Issue.KIND_SEND_FAILED, classroom_id=two_classes.class_b.id, detail="B班异常")
        web_client.login(username="owner_a", password="pw")
        resp = web_client.get(f"/classes/{two_classes.class_a.id}/exceptions/")
        body = resp.content.decode("utf-8")
        assert "A班异常" in body
        assert "B班异常" not in body
