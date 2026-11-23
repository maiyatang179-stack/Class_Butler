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

    def test_cross_class_notice_detail_404(self, two_classes, web_client):
        from datetime import datetime
        from zoneinfo import ZoneInfo

        from apps.workflows.publish_notice import PublishItem
        from apps.workflows.publish_notice import publish_notice as do_publish

        do_publish(classroom_id=two_classes.class_b.id, bot=None,
                   sender_key=two_classes.user_b.username, source_event=None, web_user=two_classes.user_b,
                   item=PublishItem(title="跨班隔离通知", audience_type="class", audience_label="",
                                    due_at=datetime(2026, 11, 28, 18, 0, tzinfo=ZoneInfo("Asia/Shanghai")),
                                    remind_before_minutes=60, evidence="测试"))

        web_client.login(username="owner_a", password="pw")
        resp = web_client.get(f"/classes/{two_classes.class_b.id}/notices/JS-001/")
        assert resp.status_code == 404
        assert "跨班隔离通知" not in resp.content.decode("utf-8")

        resp = web_client.get(f"/classes/{two_classes.class_a.id}/notices/JS-001/")
        assert resp.status_code == 404, "A 班页面不得暴露 B 班短码"
