"""第 19 批：管理员的班级总览改成“院系 → 班级（按年级分组）”；建班可填院系、专业、年级，班主任用下拉选。"""

import pytest
from django.urls import reverse

from apps.roster.models import AuditEvent, ClassRole, Classroom, Department, Student

pytestmark = pytest.mark.django_db


@pytest.fixture
def admin_user(django_user_model):
    return django_user_model.objects.create_superuser("root_admin", password="pw-admin-123")


def _create(client, **data):
    data.setdefault("name", "会计三班")
    data.setdefault("prefix", "KJ")
    return client.post(reverse("console-class-create"), data)


def test_create_with_department_major_grade(client, admin_user, two_classes):
    client.force_login(admin_user)
    _create(client, department="经济管理学院", major="会计学", grade="2025级")
    classroom = Classroom.objects.get(short_prefix="KJ")
    assert classroom.department.name == "经济管理学院"
    assert (classroom.major, classroom.grade) == ("会计学", "2025级")
    _create(client, name="会计四班", prefix="KJ4", department="  经济管理学院 ")
    assert Department.objects.count() == 1, "同名院系自动归并，不重复建"
    assert Classroom.objects.get(short_prefix="KJ4").department == classroom.department


def test_grade_without_department_allowed(client, admin_user, two_classes):
    """有的学校不分院系，只按年级管理：不填院系也能填年级、专业。"""
    client.force_login(admin_user)
    _create(client, grade="2025级", major="会计学")
    classroom = Classroom.objects.get(short_prefix="KJ")
    assert classroom.department is None and classroom.grade == "2025级"
    html = client.get(reverse("console-department", args=["none"])).content.decode()
    assert "2025级" in html and "会计三班" in html


def test_empty_department_hidden(client, admin_user, two_classes):
    Department.objects.create(name="打错的学院")
    client.force_login(admin_user)
    assert "打错的学院" not in client.get(reverse("console-overview")).content.decode()


def test_monitor_only_account_not_in_teacher_dropdown(client, admin_user, two_classes):
    client.force_login(admin_user)
    page = client.get(reverse("console-class-create")).content.decode()
    html = page.split('<select id="class-teacher" name="teacher">')[1].split("</select>")[0]
    assert "teacher_a" not in html, "只当过学委的账号不能选做班主任"
    assert _create(client, teacher=str(two_classes.teacher_a.pk)).status_code == 200
    assert not Classroom.objects.filter(short_prefix="KJ").exists()


def test_admin_back_from_notices_returns_to_department(client, admin_user, two_classes):
    dept = Department.objects.create(name="物流学院")
    Classroom.objects.filter(pk=two_classes.class_a.pk).update(department=dept)
    client.force_login(admin_user)
    html = client.get(reverse("console-notices", args=[two_classes.class_a.pk]) + "?from=classes").content.decode()
    assert reverse("console-department", args=[str(dept.pk)]) in html and "返回院系" in html
    client.force_login(two_classes.user_a)
    html = client.get(reverse("console-notices", args=[two_classes.class_a.pk]) + "?from=classes").content.decode()
    assert "返回院系" not in html, "老师仍回班级总览"


def test_teacher_dropdown_lists_only_staff_accounts(client, admin_user, two_classes, django_user_model):
    stu = django_user_model.objects.create_user("stu_x", password="pw")
    Student.objects.create(student_no="X9", name="学生乙", web_user=stu)
    fresh = django_user_model.objects.create_user("new_teacher", password="pw", first_name="新老师")
    client.force_login(admin_user)
    page = client.get(reverse("console-class-create")).content.decode()
    html = page.split('<select id="class-teacher" name="teacher">')[1].split("</select>")[0]
    assert "owner_a" in html and "新老师（new_teacher）" in html
    assert "stu_x" not in html and "root_admin" not in html, "学生账号、管理员不出现在下拉里"
    assert html.index("owner_a") < html.index("new_teacher"), "已任教的老师排在前面"
    _create(client, teacher=str(fresh.pk))
    assert ClassRole.objects.filter(classroom__short_prefix="KJ", web_user=fresh, role=ClassRole.ROLE_TEACHER).exists()


def test_admin_overview_is_department_list(client, admin_user, two_classes):
    dept = Department.objects.create(name="物流学院")
    two_classes.class_a.department = dept
    two_classes.class_a.save()
    client.force_login(admin_user)
    html = client.get(reverse("console-overview")).content.decode()
    assert "物流学院" in html and "未分院系" in html and 'class="org-list"' in html
    assert 'class="grid"' not in html, "管理员第一级不再是大卡片网格"
    assert reverse("console-department", args=[str(dept.pk)]) in html


def test_department_page_groups_by_grade_and_filters(client, admin_user, two_classes):
    dept = Department.objects.create(name="物流学院")
    Classroom.objects.filter(pk=two_classes.class_a.pk).update(department=dept, grade="2024级", major="物流管理")
    Classroom.objects.filter(pk=two_classes.class_b.pk).update(department=dept, grade="2025级", major="电子商务")
    client.force_login(admin_user)
    url = reverse("console-department", args=[str(dept.pk)])
    html = client.get(url).content.decode()
    assert html.index("2025级") < html.index("2024级"), "新年级排前面"
    assert "物流一班" in html and "计算机二班" in html
    filtered = client.get(url, {"major": "物流管理"}).content.decode()
    assert "物流一班" in filtered and "计算机二班" not in filtered
    searched = client.get(url, {"q": "计算机"}).content.decode()
    assert "计算机二班" in searched and "物流一班" not in searched


def test_unassigned_page_and_bad_keys(client, admin_user, two_classes):
    client.force_login(admin_user)
    html = client.get(reverse("console-department", args=["none"])).content.decode()
    assert "物流一班" in html and "未填年级" in html
    assert client.get(reverse("console-department", args=["not-a-uuid"])).status_code == 404
    assert client.get(reverse("console-department",
                              args=["00000000-0000-0000-0000-000000000000"])).status_code == 404


def test_class_settings_moves_class(client, admin_user, two_classes):
    client.force_login(admin_user)
    url = reverse("console-class-settings", args=[two_classes.class_a.pk])
    assert "WL" in client.get(url).content.decode()
    resp = client.post(url, {"name": "物流一班（新）", "department": "物流学院", "major": "", "grade": "2024级"})
    classroom = Classroom.objects.get(pk=two_classes.class_a.pk)
    assert classroom.name == "物流一班（新）" and classroom.department.name == "物流学院"
    assert classroom.short_prefix == "WL", "编号前缀不能改"
    assert resp.status_code == 302 and resp.url.startswith(reverse("console-department", args=[str(classroom.department_id)]))
    assert AuditEvent.objects.filter(action="classroom.update", classroom=classroom).exists()
    roster = client.get(reverse("console-roster", args=[classroom.pk])).content.decode()
    assert "班级设置" in roster and reverse("console-department", args=[str(classroom.department_id)]) in roster


def test_teacher_view_unchanged_and_no_admin_pages(client, two_classes):
    client.force_login(two_classes.user_a)
    html = client.get(reverse("console-overview")).content.decode()
    assert 'class="grid"' in html and "物流一班" in html, "老师仍看自己的班级卡片"
    assert client.get(reverse("console-department", args=["none"])).status_code == 404
    assert client.get(reverse("console-class-settings", args=[two_classes.class_a.pk])).status_code == 404
    roster = client.get(reverse("console-roster", args=[two_classes.class_a.pk])).content.decode()
    assert "班级设置" not in roster
