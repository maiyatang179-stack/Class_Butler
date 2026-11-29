"""第 18 批：网站里新建班级（管理员）、给名册同学批量开通账号（管理员和本班老师）。"""

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from apps.roster.models import AuditEvent, ClassRole, Classroom, Membership, Student

pytestmark = pytest.mark.django_db


@pytest.fixture
def admin_user(django_user_model):
    return django_user_model.objects.create_superuser("root_admin", password="pw-admin-123")


def _create(client, **data):
    return client.post(reverse("console-class-create"), data)


# ---------- 新建班级 ----------

def test_admin_creates_class_with_teacher(client, admin_user, two_classes):
    client.force_login(admin_user)
    assert "新建班级" in client.get(reverse("console-overview")).content.decode()
    resp = _create(client, name="会计三班", prefix="kj", teacher=str(two_classes.user_b.pk))
    classroom = Classroom.objects.get(short_prefix="KJ")
    assert resp.status_code == 302 and resp.url.endswith(f"/classes/{classroom.pk}/roster/?created=1")
    assert classroom.name == "会计三班"
    assert ClassRole.objects.filter(classroom=classroom, web_user=two_classes.user_b,
                                    role=ClassRole.ROLE_TEACHER).exists()
    audit = AuditEvent.objects.get(action="classroom.create", classroom=classroom)
    assert audit.actor == "root_admin" and "老师 owner_b" in audit.summary, "只记一条，带上操作人"
    page = client.get(resp.url).content.decode()
    assert "班级已创建" in page


@pytest.mark.parametrize("data, message", [
    ({"name": "", "prefix": "KJ"}, "请填写班级名称"),
    ({"name": "会计三班", "prefix": "1KJ"}, "英文字母开头"),
    ({"name": "会计三班", "prefix": "K-J"}, "英文字母开头"),
    ({"name": "会计三班", "prefix": "wl"}, "已被其他班级使用"),
    ({"name": "会计三班", "prefix": "KJ", "teacher": "999999"}, "选择的班主任账号不可用"),
])
def test_create_class_validation(client, admin_user, two_classes, data, message):
    client.force_login(admin_user)
    before = Classroom.objects.count()
    resp = _create(client, **data)
    assert resp.status_code == 200 and message in resp.content.decode()
    assert Classroom.objects.count() == before, "校验失败不能留下半个班级"


def test_student_account_cannot_be_teacher(client, admin_user, two_classes, django_user_model):
    stu = django_user_model.objects.create_user("stu_t", password="pw")
    Student.objects.create(student_no="T1", name="学生甲", web_user=stu)
    client.force_login(admin_user)
    resp = _create(client, name="会计三班", prefix="KJ", teacher=str(stu.pk))
    assert "选择的班主任账号不可用" in resp.content.decode()
    assert not Classroom.objects.filter(short_prefix="KJ").exists()


def test_non_admin_cannot_create_class(client, two_classes):
    client.force_login(two_classes.user_a)
    assert client.get(reverse("console-class-create")).status_code == 404
    assert _create(client, name="x", prefix="XX").status_code == 404
    assert "新建班级" not in client.get(reverse("console-overview")).content.decode()


# ---------- 批量开通账号 ----------

def _open(client, classroom):
    return client.post(reverse("console-open-accounts", args=[classroom.pk]))


def test_teacher_opens_accounts_once(client, two_classes):
    classroom = two_classes.class_a
    pending = Membership.objects.filter(classroom=classroom, active=True, student__web_user__isnull=True).count()
    assert pending > 0
    client.force_login(two_classes.user_a)
    roster = client.get(reverse("console-roster", args=[classroom.pk])).content.decode()
    assert f"为未开通的 {pending} 位同学开通账号" in roster and 'enctype="multipart/form-data"' in roster

    resp = _open(client, classroom)
    assert resp.status_code == 200
    assert resp["Cache-Control"] == "no-store"
    html = resp.content.decode()
    assert f"已开通 {pending} 个账号" in html and "初始密码只显示这一次" in html

    first = Membership.objects.filter(classroom=classroom).select_related("student__web_user").order_by("student__student_no").first()
    user = first.student.web_user
    assert user.username == first.student.student_no and user.first_name == first.student.name
    password = html.split(f"<td>{user.username}</td><td><code>")[1].split("</code>")[0]
    assert len(password) == 10
    assert user.has_usable_password() and password not in user.password, "数据库里只存哈希"
    client.logout()
    assert client.login(username=user.username, password=password), "初始密码可以登录"

    client.force_login(two_classes.user_a)
    again = _open(client, classroom).content.decode()
    assert "没有新开通的账号" in again and "都已经有网站账号" in again
    assert 'id="open-accounts-form"' not in client.get(reverse("console-roster", args=[classroom.pk])).content.decode()
    assert AuditEvent.objects.filter(action="roster.open_accounts", classroom=classroom).count() == 1
    assert password not in AuditEvent.objects.get(action="roster.open_accounts").summary


def test_taken_username_is_skipped_not_linked(client, two_classes, django_user_model):
    classroom = two_classes.class_a
    member = Membership.objects.filter(classroom=classroom, student__web_user__isnull=True).select_related("student").first()
    other = django_user_model.objects.create_user(member.student.student_no.upper(), password="pw")
    client.force_login(two_classes.user_a)
    html = _open(client, classroom).content.decode()
    member.student.refresh_from_db()
    assert member.student.web_user is None, "不能把已有账号绑给学生"
    assert "已被其他账号使用" in html
    other.refresh_from_db()
    assert other.check_password("pw"), "已有账号的密码不变"


def test_inactive_and_other_class_untouched(client, two_classes):
    inactive = Membership.objects.filter(classroom=two_classes.class_a, student__web_user__isnull=True).first()
    inactive.active = False
    inactive.save(update_fields=["active"])
    client.force_login(two_classes.user_a)
    _open(client, two_classes.class_a)
    inactive.student.refresh_from_db()
    assert inactive.student.web_user is None
    only_b = Membership.objects.filter(classroom=two_classes.class_b).exclude(
        student__in=Membership.objects.filter(classroom=two_classes.class_a).values("student"))
    assert only_b.exists() and not only_b.filter(student__web_user__isnull=False).exists(), "只在别班的同学不开通"


def test_open_accounts_permissions(client, two_classes):
    classroom = two_classes.class_a
    client.force_login(two_classes.teacher_a)  # 学委
    assert _open(client, classroom).status_code == 404
    client.force_login(two_classes.user_b)  # 别班老师
    assert _open(client, classroom).status_code == 404
    client.force_login(two_classes.user_a)
    assert client.get(reverse("console-open-accounts", args=[classroom.pk])).status_code == 405
    assert get_user_model().objects.filter(student_profile__isnull=False).count() == 0


# ---------- 重置密码、重复提交 ----------

def _reset(client, classroom, student):
    return client.post(reverse("console-reset-password", args=[classroom.pk, student.pk]))


def test_reset_password_shows_new_password_once(client, two_classes):
    classroom = two_classes.class_a
    client.force_login(two_classes.user_a)
    _open(client, classroom)
    member = Membership.objects.filter(classroom=classroom, student__web_user__isnull=False).select_related("student__web_user").first()
    roster = client.get(reverse("console-roster", args=[classroom.pk])).content.decode()
    assert "重置密码" in roster
    resp = _reset(client, classroom, member.student)
    assert resp.status_code == 200 and resp["Cache-Control"] == "no-store"
    html = resp.content.decode()
    username = member.student.web_user.username
    password = html.split(f"<td>{username}</td><td><code>")[1].split("</code>")[0]
    client.logout()
    assert client.login(username=username, password=password)
    assert AuditEvent.objects.filter(action="roster.reset_password", object_ref=member.student.student_no).exists()


def test_reset_refuses_staff_like_accounts(client, two_classes, django_user_model):
    classroom = two_classes.class_a
    member = Membership.objects.filter(classroom=classroom, student__web_user__isnull=True).select_related("student").first()
    member.student.web_user = two_classes.user_b  # 一个老师账号被挂在学生上
    member.student.save(update_fields=["web_user"])
    client.force_login(two_classes.user_a)
    html = _reset(client, classroom, member.student).content.decode()
    assert "请到后台修改密码" in html
    two_classes.user_b.refresh_from_db()
    assert two_classes.user_b.check_password("pw"), "老师账号的密码不能被改"


def test_reset_other_class_student_rejected(client, two_classes):
    only_b = Membership.objects.filter(classroom=two_classes.class_b).exclude(
        student__in=Membership.objects.filter(classroom=two_classes.class_a).values("student")).first()
    client.force_login(two_classes.user_a)
    html = _reset(client, two_classes.class_a, only_b.student).content.decode()
    assert "不在本班名册" in html
    client.force_login(two_classes.teacher_a)  # 学委
    assert _reset(client, two_classes.class_a, only_b.student).status_code == 404


def test_open_conflict_rolls_back_with_message(client, two_classes, monkeypatch):
    from django.db import OperationalError

    def boom(actor, classroom):
        raise OperationalError("database is locked")

    monkeypatch.setattr("apps.roster.accounts._open_student_accounts", boom)
    client.force_login(two_classes.user_a)
    html = _open(client, two_classes.class_a).content.decode()
    assert "有另一次开通正在进行" in html and "没有新开通的账号" not in html


def test_roster_submit_only_once_script(client, two_classes):
    client.force_login(two_classes.user_a)
    html = client.get(reverse("console-roster", args=[two_classes.class_a.pk])).content.decode()
    assert "f.dataset.sent" in html, "开通和重置按钮只提交一次"
