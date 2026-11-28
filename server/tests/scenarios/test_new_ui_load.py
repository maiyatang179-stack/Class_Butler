"""第 11 批新界面：/ui/ 资源视图、页面资源加载顺序与 body 角色属性。"""

import pytest
from django.urls import reverse

pytestmark = pytest.mark.django_db

_ASSETS = [
    ("liquid-glass.css", "text/css"),
    ("studio-controls.css", "text/css"),
    ("studio-controls.js", "application/javascript"),
    ("liquid-glass.js", "application/javascript"),
    ("stable-actions.js", "application/javascript"),
]


class TestUiAssetView:
    @pytest.mark.parametrize("name,content_type", _ASSETS)
    def test_allowed_files_return_200(self, client, name, content_type):
        resp = client.get(f"/ui/{name}")
        assert resp.status_code == 200
        assert resp.headers["Content-Type"] == f"{content_type}; charset=utf-8"
        assert resp.headers["Cache-Control"] == "public, max-age=86400"
        assert len(b"".join(resp.streaming_content)) > 0

    @pytest.mark.parametrize("name", [
        "viewer.js", "viewer.css", "viewer.html", "server.py",
        "Liquid-Glass.css", "STABLE-ACTIONS.JS", "liquid-glass.CSS",
        "evil.css", "", "liquid-glass.css.bak",
    ])
    def test_unknown_names_return_404(self, client, name):
        assert client.get(f"/ui/{name}").status_code == 404

    @pytest.mark.parametrize("name", ["../settings.py", "..%2Fsettings.py", "a/b.js"])
    def test_traversal_attempts_return_404(self, client, name):
        assert client.get(f"/ui/{name}").status_code == 404

    def test_accessible_without_login(self, client):
        resp = client.get("/ui/liquid-glass.css")
        assert resp.status_code == 200

    def test_asset_matches_design_delivery(self):
        from pathlib import Path

        repo = Path(__file__).resolve().parents[3]
        for name, _ in _ASSETS:
            source = repo / "Class_Butler_UI_lab" / "liquid-glass-demo" / name
            target = repo / "server" / "apps" / "console" / "ui_assets" / name
            assert source.read_bytes() == target.read_bytes(), f"{name} 应与设计交付原件一致"


class TestPageAssets:
    def _assert_asset_order(self, body):
        positions = []
        for name, _ in _ASSETS:
            pos = body.find(f"/ui/{name}?v=11")
            assert pos >= 0, f"{name} 未加载"
            positions.append(pos)
        assert positions == sorted(positions), "5 个资源应按设计顺序加载"

    def test_login_page_loads_assets_in_order(self, client):
        body = client.get(reverse("console-login")).content.decode()
        self._assert_asset_order(body)

    def _login_teacher(self, client, two_classes):
        client.force_login(two_classes.user_a)

    def test_tasks_page_loads_assets_in_order(self, client, two_classes):
        self._login_teacher(client, two_classes)
        body = client.get(reverse("my-tasks")).content.decode()
        self._assert_asset_order(body)

    def test_chat_list_loads_assets_in_order(self, client, two_classes):
        self._login_teacher(client, two_classes)
        body = client.get(reverse("chat-list")).content.decode()
        self._assert_asset_order(body)

    def test_assistant_page_loads_assets_in_order(self, client, two_classes):
        self._login_teacher(client, two_classes)
        body = client.get(reverse("assistant-chat")).content.decode()
        self._assert_asset_order(body)

    def test_overview_page_loads_assets_in_order(self, client, two_classes):
        self._login_teacher(client, two_classes)
        body = client.get(reverse("console-overview")).content.decode()
        self._assert_asset_order(body)

    def test_ai_settings_page_loads_assets_in_order(self, client, django_user_model):
        admin = django_user_model.objects.create_superuser("ui11_page_admin", password="pw")
        client.force_login(admin)
        body = client.get(reverse("ai-settings")).content.decode()
        self._assert_asset_order(body)


class TestBodyAttributes:
    def test_admin_attributes(self, client, django_user_model):
        admin = django_user_model.objects.create_superuser("ui11_body_admin", password="pw")
        client.force_login(admin)
        body = client.get(reverse("assistant-chat")).content.decode()
        assert 'data-ui-admin="true"' in body
        assert 'data-ui-class-roles=""' in body

    def test_teacher_attributes(self, client, two_classes):
        client.force_login(two_classes.user_a)
        body = client.get(reverse("assistant-chat")).content.decode()
        assert 'data-ui-admin="false"' in body
        assert 'data-ui-class-roles="teacher"' in body

    def test_monitor_attributes(self, client, two_classes):
        client.force_login(two_classes.teacher_a)
        body = client.get(reverse("assistant-chat")).content.decode()
        assert 'data-ui-admin="false"' in body
        assert 'data-ui-class-roles="monitor"' in body

    def _student(self, django_user_model, classroom):
        from apps.roster.models import Membership

        user = django_user_model.objects.create_user("ui11_body_student", password="pw")
        membership = Membership.objects.filter(
            classroom=classroom, student__web_user__isnull=True
        ).first()
        membership.student.web_user = user
        membership.student.save()
        return user

    def test_student_attributes(self, client, two_classes, django_user_model):
        user = self._student(django_user_model, two_classes.class_a)
        client.force_login(user)
        body = client.get(reverse("my-tasks")).content.decode()
        assert 'data-ui-admin="false"' in body
        assert 'data-ui-class-roles=""' in body, "学生没有班级角色"

    def test_roles_dedup_and_order(self, client, two_classes, django_user_model):
        from apps.roster.models import ClassRole

        user = django_user_model.objects.create_user("ui11_multi_teacher", password="pw")
        ClassRole.objects.create(
            classroom=two_classes.class_a, web_user=user, role=ClassRole.ROLE_TEACHER)
        ClassRole.objects.create(
            classroom=two_classes.class_b, web_user=user, role=ClassRole.ROLE_MONITOR)
        client.force_login(user)
        body = client.get(reverse("assistant-chat")).content.decode()
        assert 'data-ui-class-roles="monitor teacher"' in body, "多班角色应排序输出"
        same = django_user_model.objects.create_user("ui11_same_teacher", password="pw")
        ClassRole.objects.create(
            classroom=two_classes.class_a, web_user=same, role=ClassRole.ROLE_TEACHER)
        ClassRole.objects.create(
            classroom=two_classes.class_b, web_user=same, role=ClassRole.ROLE_TEACHER)
        client.force_login(same)
        body = client.get(reverse("assistant-chat")).content.decode()
        assert 'data-ui-class-roles="teacher"' in body, "两个班的同角色应去重"

    def test_anonymous_attributes(self, client):
        body = client.get(reverse("console-login")).content.decode()
        assert 'data-ui-admin="false"' in body
        assert 'data-ui-class-roles=""' in body

    def test_fragment_does_not_query_roles(self, client, two_classes, django_user_model):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        from apps.roster.models import Membership

        user = django_user_model.objects.create_user("ui11_frag_student", password="pw")
        membership = Membership.objects.filter(
            classroom=two_classes.class_a, student__web_user__isnull=True
        ).first()
        membership.student.web_user = user
        membership.student.save()
        client.force_login(user)
        from apps.notices.models import Assignment

        if not Assignment.objects.filter(
                notice__classroom=two_classes.class_a).exists():
            self._publish_default(two_classes)
        with CaptureQueriesContext(connection) as captured:
            resp = client.get("/tasks/?fragment=1")
        assert resp.status_code == 200
        assert len(captured) <= 10, (
            f"fragment 查询次数不应超过 10，实际 {len(captured)}"
        )
        classrole_queries = [
            q for q in captured if "classrole" in q["sql"].lower()]
        assert len(classrole_queries) == 1, (
            "fragment 只应保留 workspace 既有的一次角色权限查询，"
            f"新界面的 ui_class_roles 不得再触发查询，实际 {len(classrole_queries)} 次"
        )

    def _publish_default(self, two_classes):
        from datetime import datetime
        from zoneinfo import ZoneInfo

        from apps.workflows.publish_notice import PublishItem, publish_notice

        publish_notice(
            classroom=two_classes.class_a, author=two_classes.user_a,
            item=PublishItem(
                title="交实验报告", audience_type="class", audience_label="",
                due_at=datetime(2026, 12, 30, 18, tzinfo=ZoneInfo("Asia/Shanghai")),
                remind_before_minutes=120, evidence="交实验报告",
            ),
        )
