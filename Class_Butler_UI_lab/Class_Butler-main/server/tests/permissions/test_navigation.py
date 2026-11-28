"""任务四：四入口导航骨架。

入口最多 4 个（待办/消息/班级 + 管理员 AI 设置）；学生班级入口指向
只读我的班级；进群聊后手机端隐藏底部标签栏（模板 in-room 状态配合 CSS）。
"""

import pytest

from apps.roster.models import Membership, Student

pytestmark = pytest.mark.django_db


def _student(django_user_model, two_classes, username="nav-student"):
    from apps.roster.models import Team, TeamMember, TeamPlan

    user = django_user_model.objects.create_user(username, password="pw")
    student = Student.objects.create(student_no=f"N{username[-4:]}", name=username, web_user=user)
    membership = Membership.objects.create(classroom=two_classes.class_a, student=student)
    plan = TeamPlan.objects.create(
        classroom=two_classes.class_a, title="导航方案", mode="self", active=True
    )
    team = Team.objects.create(plan=plan, name="第一组", sort=0)
    TeamMember.objects.create(plan=plan, team=team, membership=membership)
    return user


def test_student_nav_points_to_my_classes(two_classes, client, django_user_model):
    user = _student(django_user_model, two_classes)
    client.force_login(user)
    body = client.get("/my-classes/").content.decode()
    assert "物流一班" in body
    assert "第一组" in body
    nav = client.get("/tasks/").content.decode()
    assert 'href="/my-classes/"' in nav
    assert "AI 设置" not in nav


def test_monitor_nav_points_to_classes_overview(two_classes, client):
    client.force_login(two_classes.teacher_a)
    nav = client.get("/tasks/").content.decode()
    assert 'href="/classes/"' in nav
    assert "AI 设置" not in nav


def test_admin_sees_ai_settings_on_overview(two_classes, client, django_user_model):
    admin = django_user_model.objects.create_superuser("nav-admin", password="pw")
    client.force_login(admin)
    nav = client.get("/tasks/").content.decode()
    assert "AI 设置" not in nav, "侧栏不得出现 AI 设置入口"
    overview = client.get("/classes/").content.decode()
    assert "AI 设置" in overview, "管理员班级页应显示 AI 设置按钮"
    assert 'href="/classes/"' in nav


def test_monitor_overview_has_no_ai_settings(two_classes, client):
    client.force_login(two_classes.teacher_a)
    overview = client.get("/classes/").content.decode()
    assert "AI 设置" not in overview, "学委班级页不显示 AI 设置"


def test_sidebar_only_on_chat_pages(two_classes, client):
    client.force_login(two_classes.user_a)
    tasks_body = client.get("/tasks/").content.decode()
    assert 'class="sidebar"' not in tasks_body, "待办页不显示群聊列表栏"
    classes_body = client.get("/classes/").content.decode()
    assert 'class="sidebar"' not in classes_body, "班级页不显示群聊列表栏"
    chat_body = client.get("/chats/").content.decode()
    assert '<h1>消息</h1>' in chat_body, "消息页显示列表栏且标题为消息"


def test_chat_page_uses_in_room_state(two_classes, client):
    client.force_login(two_classes.user_a)
    body = client.get(f"/chats/{two_classes.class_a.id}/").content.decode()
    assert "in-room" in body, "群聊页主体应带 in-room 状态（手机端隐藏底部标签栏）"


def test_chat_list_label_is_messages(two_classes, client):
    client.force_login(two_classes.user_a)
    nav = client.get("/chats/").content.decode()
    assert "消息" in nav


def test_navigation_has_five_entries_for_manager(two_classes, client, django_user_model):
    admin = django_user_model.objects.create_superuser("nav-admin2", password="pw")
    client.force_login(admin)
    nav = client.get("/tasks/").content.decode()
    for label in ("<span>待办</span>", "<span>消息</span>", "<span>助手</span>", "<span>班级</span>"):
        assert label in nav


def test_navigation_has_no_assistant_entry_for_student(two_classes, client, django_user_model):
    user = _student(django_user_model, two_classes, "nav-student2")
    client.force_login(user)
    nav = client.get("/tasks/").content.decode()
    assert "<span>助手</span>" not in nav, "学生不得看到助手入口"
