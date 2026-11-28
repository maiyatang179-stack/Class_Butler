"""6B 学生选组与老师处理：待办卡片、选组页、随机分配、取消失效。"""

from datetime import UTC, datetime, timedelta

import pytest
from django.urls import reverse

from apps.notices.models import Notice
from apps.roster.models import Membership, Student, TeamMember
from apps.roster.teams import create_temp_plan, join_temp_team
from apps.workflows.class_actions import cancel_notice
from apps.workflows.publish_notice import PublishItem, publish_notice

pytestmark = pytest.mark.django_db

_NOW = datetime(2026, 11, 24, 9, 0, tzinfo=UTC)
_DUE = _NOW + timedelta(days=2)


@pytest.fixture
def frozen_now(monkeypatch):
    monkeypatch.setattr("django.utils.timezone.now", lambda: _NOW)
    return _NOW


def _make_student(django_user_model, classroom, no, name):
    user = django_user_model.objects.create_user(f"tp_{no}", password="pw")
    student = Student.objects.create(student_no=no, name=name, web_user=user)
    Membership.objects.create(classroom=classroom, student=student, active=True)
    return user, student


def _team_notice(room, author, team_size=3, mode="self", deadline=None):
    plan = create_temp_plan(room, "交实训报告", team_size, mode, deadline)
    notice = publish_notice(
        classroom=room, author=author,
        item=PublishItem("交实训报告", "class", "", _DUE, 60, "交实训报告"),
        notice_team_plan=plan,
    )
    return plan, notice


def test_student_joins_team_from_task_page(two_classes, frozen_now, client, django_user_model):
    """学生待办显示选择小组按钮，选组页加入后显示我的小组。"""
    room = two_classes.class_a
    user, student = _make_student(django_user_model, room, "T901", "选组甲")
    plan, notice = _team_notice(room, two_classes.user_a, deadline=_NOW + timedelta(hours=2))
    client.force_login(user)
    assignment = notice.assignment_set.get(student=student)

    body = client.get(reverse("my-tasks")).content.decode()
    assert "去选小组" in body
    assert "还没分组" in body

    url = reverse("task-team", args=[assignment.pk])
    body = client.get(url).content.decode()
    assert "第1组" in body and "第2组" in body
    assert "加入" in body

    resp = client.post(url, {"team_name": "第2组"})
    assert resp.status_code == 200, "加入成功应留在本页"
    body = resp.content.decode()
    assert "已加入第2组" in body, "留页提示应写明加入结果"
    assert TeamMember.objects.get(plan=plan, membership__student=student).team.name == "第2组"

    body = client.get(reverse("my-tasks")).content.decode()
    assert "去选小组" not in body, "已分组后不再显示去选小组按钮"
    assert "查看小组" in body, "已分组后显示查看小组入口"
    assert "我的小组：第2组（1/3 人）" in body


def test_full_team_cannot_join(two_classes, frozen_now, client, django_user_model):
    """满员的组没有加入按钮，强行 POST 也被拒绝并提示。"""
    room = two_classes.class_a
    u1, s1 = _make_student(django_user_model, room, "T911", "满员甲")
    u2, s2 = _make_student(django_user_model, room, "T912", "满员乙")
    plan, notice = _team_notice(room, two_classes.user_a, team_size=1, deadline=_NOW + timedelta(hours=2))
    join_temp_team(u1, plan, "第1组")
    client.force_login(u2)
    assignment = notice.assignment_set.get(student=s2)

    url = reverse("task-team", args=[assignment.pk])
    body = client.get(url).content.decode()
    assert "已满" in body

    resp = client.post(url, {"team_name": "第1组"})
    assert resp.status_code == 200, "加入失败应回到选组页并提示"
    assert "已经满" in resp.content.decode()
    assert not TeamMember.objects.filter(plan=plan, membership__student=s2).exists()


def test_deadline_passed_hides_join_button(two_classes, frozen_now, client, django_user_model):
    """过了组队截止时间，待办卡片不再显示选择小组按钮。"""
    room = two_classes.class_a
    user, _student = _make_student(django_user_model, room, "T921", "截止甲")
    _team_notice(room, two_classes.user_a, deadline=_NOW - timedelta(hours=1))
    client.force_login(user)

    body = client.get(reverse("my-tasks")).content.decode()
    assert "去选小组" not in body, "截止时间已过，去选按钮应消失"
    assert "还没分组" in body


def test_task_team_page_only_for_owner(two_classes, frozen_now, client, django_user_model):
    """只有这条待办的本人能访问选组页，其他人一律 404。"""
    room = two_classes.class_a
    user, student = _make_student(django_user_model, room, "T931", "本人甲")
    _team_notice(room, two_classes.user_a, deadline=_NOW + timedelta(hours=2))
    client.force_login(user)
    assignment = Notice.objects.filter(classroom=room).first().assignment_set.get(student=student)
    url = reverse("task-team", args=[assignment.pk])
    assert client.get(url).status_code == 200

    other = django_user_model.objects.create_user("tp_T932", password="pw")
    client.force_login(other)
    assert client.get(url).status_code == 404

    client.force_login(two_classes.user_b)
    assert client.get(url).status_code == 404, "外班老师也不能访问"


def test_teacher_random_fill_after_deadline(two_classes, frozen_now, client, django_user_model):
    """组队截止后老师待办出现随机分配卡片，分配后所有人都有组。"""
    room = two_classes.class_a
    _make_student(django_user_model, room, "T941", "学生甲")
    plan, notice = _team_notice(room, two_classes.user_a, deadline=_NOW - timedelta(hours=1))
    client.force_login(two_classes.user_a)

    body = client.get(reverse("my-tasks")).content.decode()
    unassigned = Membership.objects.filter(classroom=room, active=True).count()
    assert "组队已截止" in body
    assert f"还有 {unassigned} 人没分组" in body
    assert "随机分配" in body

    resp = client.post(reverse("task-team-fill", args=[notice.pk]))
    assert resp.status_code == 302
    assert TeamMember.objects.filter(plan=plan).count() == unassigned, "随机分配后人人都有组"

    body = client.get(reverse("my-tasks")).content.decode()
    assert "组队已截止" not in body, "补齐后卡片消失"


def test_random_fill_forbidden_for_outsider(two_classes, frozen_now, client, django_user_model):
    """外班老师/学生不能随机分配（404）。"""
    room = two_classes.class_a
    _team_notice(room, two_classes.user_a, deadline=_NOW - timedelta(hours=1))
    notice = Notice.objects.filter(classroom=room).first()

    outsider = django_user_model.objects.create_user("tp_T951", password="pw")
    client.force_login(outsider)
    assert client.post(reverse("task-team-fill", args=[notice.pk])).status_code == 404

    client.force_login(two_classes.user_b)
    assert client.post(reverse("task-team-fill", args=[notice.pk])).status_code == 404


def test_cancel_notice_deactivates_temp_plan(two_classes, frozen_now, client, django_user_model):
    """取消通知后它的临时方案 active=False，选组入口随之关闭。"""
    room = two_classes.class_a
    user, student = _make_student(django_user_model, room, "T961", "取消甲")
    plan, notice = _team_notice(room, two_classes.user_a, deadline=_NOW + timedelta(hours=2))
    client.force_login(user)
    assignment = notice.assignment_set.get(student=student)

    assert cancel_notice(notice, "teacher", two_classes.user_a) is True
    plan.refresh_from_db()
    assert plan.active is False, "取消通知后临时方案失效"
    assert client.get(reverse("task-team", args=[assignment.pk])).status_code == 200

    body = client.get(reverse("my-tasks")).content.decode()
    assert "去选小组" not in body, "方案失效后待办不再显示去选小组"


@pytest.mark.parametrize("expired", [True, False])
def test_closed_team_page_for_owner(two_classes, frozen_now, client, django_user_model, expired):
    user, student = _make_student(django_user_model, two_classes.class_a, "T991", "同学")
    plan, notice = _team_notice(two_classes.class_a, two_classes.user_a, deadline=_NOW - timedelta(hours=1) if expired else None)
    if not expired:
        plan.active = False
        plan.save()
    assignment = notice.assignment_set.get(student=student)
    url = reverse("task-team", args=[assignment.pk])
    client.force_login(user)
    response = client.get(url)
    assert response.status_code == 200
    assert "组队已截止" in response.content.decode()
    assert "如需调整请联系老师" in response.content.decode()
    assert response.context["workspace_section"] == "tasks"
    client.force_login(two_classes.user_b)
    assert client.get(url).status_code == 404


def test_long_term_plan_has_no_join_link(two_classes, frozen_now, client, django_user_model):
    from apps.workflows.class_dashboard import assignment_team_info
    user, student = _make_student(django_user_model, two_classes.class_a, "T992", "同学")
    plan, notice = _team_notice(two_classes.class_a, two_classes.user_a)
    plan.scope = "class"
    plan.save()
    assignment = notice.assignment_set.get(student=student)
    assert not assignment_team_info(assignment, now=_NOW)["can_join"]
