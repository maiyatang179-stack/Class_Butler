"""任务三：登录后按角色进入对应首页。

学生（无 ClassRole 且非管理员）→ 待办；老师/学委/管理员 → 助手对话
窗口（第 5A 批起）。首页逻辑只在 campus.home 一个函数里，login_view
与根路径共用。
"""

import pytest

from apps.roster.models import Membership, Student

pytestmark = pytest.mark.django_db


def test_student_lands_on_tasks(two_classes, client, django_user_model):
    student = django_user_model.objects.create_user("home-student", password="pw")
    s = Student.objects.create(student_no="H001", name="首页学生", web_user=student)
    Membership.objects.create(classroom=two_classes.class_a, student=s)
    client.force_login(student)
    resp = client.get("/")
    assert resp.status_code == 302
    assert resp.url == "/tasks/"


def test_monitor_lands_on_assistant(two_classes, client):
    client.force_login(two_classes.teacher_a)
    resp = client.get("/")
    assert resp.status_code == 302
    assert resp.url == "/assistant/"


def test_teacher_lands_on_assistant(two_classes, client):
    client.force_login(two_classes.user_a)
    resp = client.get("/")
    assert resp.status_code == 302
    assert resp.url == "/assistant/"


def test_admin_lands_on_assistant(two_classes, client, django_user_model):
    admin = django_user_model.objects.create_superuser("home-admin", password="pw")
    client.force_login(admin)
    resp = client.get("/")
    assert resp.status_code == 302
    assert resp.url == "/assistant/"


def test_login_flow_uses_home(two_classes, client):
    client.login(username="owner_a", password="pw")
    resp = client.post("/", {"username": "teacher_a", "password": "pw"})
    assert resp.status_code == 302
    assert resp.url == "/assistant/"


def test_home_is_single_entry(two_classes):
    import inspect

    from apps.console import campus, views

    assert views.login_view.__globals__["home"] is campus.home
    source = inspect.getsource(views.login_view)
    assert "redirect(" not in source, "login_view 不得自带跳转逻辑"
