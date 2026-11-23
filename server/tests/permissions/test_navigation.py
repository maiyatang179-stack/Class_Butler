"""任务四：四入口导航骨架。

入口最多 4 个（待办/消息/班级 + 管理员 AI 设置）；学生班级入口指向
只读我的班级；进群聊后手机端隐藏底部标签栏（模板 in-room 状态配合 CSS）。
"""

import pytest

from apps.roster.models import Membership, Student

pytestmark = pytest.mark.django_db


def _student(django_user_model, two_classes, username="nav-student"):
    user = django_user_model.objects.create_user(username, password="pw")
    student = Student.objects.create(student_no=f"N{username[-4:]}", name=username, web_user=user)
    Membership.objects.create(classroom=two_classes.class_a, student=student, group_key="第一组")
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


def test_admin_nav_shows_ai_settings(two_classes, client, django_user_model):
    admin = django_user_model.objects.create_superuser("nav-admin", password="pw")
    client.force_login(admin)
    nav = client.get("/tasks/").content.decode()
    assert "AI 设置" in nav
    assert 'href="/classes/"' in nav


def test_chat_page_uses_in_room_state(two_classes, client):
    client.force_login(two_classes.user_a)
    body = client.get(f"/chats/{two_classes.class_a.id}/").content.decode()
    assert "in-room" in body, "群聊页主体应带 in-room 状态（手机端隐藏底部标签栏）"


def test_chat_list_label_is_messages(two_classes, client):
    client.force_login(two_classes.user_a)
    nav = client.get("/chats/").content.decode()
    assert "消息" in nav


def test_navigation_has_four_entries_max(two_classes, client, django_user_model):
    admin = django_user_model.objects.create_superuser("nav-admin2", password="pw")
    client.force_login(admin)
    nav = client.get("/tasks/").content.decode()
    for label in ("<span>待办</span>", "<span>消息</span>", "<span>班级</span>"):
        assert label in nav
    assert "<span>助手</span>" not in nav, "第 5 批之前不得出现助手入口"
