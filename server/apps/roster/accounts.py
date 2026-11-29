"""第 18 批：网站里新建班级、给名册里的同学批量开通账号。

- 新建班级只有管理员能做；可以顺便指定一位已有账号做本班老师。
- 开通账号：给本班还没有网站账号的同学各建一个账号，用户名就是学号，
  初始密码随机生成，只在这次结果页显示一次，数据库里只存哈希。
  学号已被别的账号用作用户名时跳过并说明原因，绝不把已有账号绑给学生。
"""

import re
import secrets
from dataclasses import dataclass, field

from django.contrib.auth import get_user_model
from django.contrib.auth.validators import UnicodeUsernameValidator
from django.core.exceptions import ValidationError
from django.db import IntegrityError, OperationalError, transaction

from apps.roster.models import AuditEvent, ClassRole, Classroom, Membership, Student
from apps.roster.services import create_classroom

PREFIX_RE = re.compile(r"^[A-Z][A-Z0-9]{0,7}$")
NAME_MAX = 64
PASSWORD_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZabcdefghjkmnpqrstuvwxyz23456789"  # 去掉了 0/O、1/l/I 这类易混字符
PASSWORD_LENGTH = 10


class ClassroomFormError(ValueError):
    """新建班级时填写有误，message 直接给用户看。"""


class AccountError(ValueError):
    """开通或重置账号没有完成，message 直接给用户看。"""


@dataclass
class OpenedAccount:
    student_no: str
    name: str
    username: str
    password: str


@dataclass
class AccountReport:
    opened: list[OpenedAccount] = field(default_factory=list)
    skipped: list[tuple[str, str, str]] = field(default_factory=list)  # (学号, 姓名, 原因)


def create_class_with_teacher(*, actor, name: str, prefix: str, teacher_username: str = "") -> Classroom:
    """管理员新建班级；teacher_username 不为空时把这个已有账号设为本班老师。

    所有校验都在建班之前做完，任何一项不通过都不会留下半个班级。
    """
    name = (name or "").strip()
    prefix = (prefix or "").strip().upper()
    teacher_username = (teacher_username or "").strip()
    if not name:
        raise ClassroomFormError("请填写班级名称")
    if len(name) > NAME_MAX:
        raise ClassroomFormError(f"班级名称不能超过 {NAME_MAX} 个字")
    if not PREFIX_RE.match(prefix):
        raise ClassroomFormError("通知编号前缀须以英文字母开头，只能用英文字母和数字，最多 8 位，例如 KJ、RJ2")
    if Classroom.objects.filter(short_prefix__iexact=prefix).exists():
        raise ClassroomFormError(f"编号前缀 {prefix} 已被其他班级使用，请换一个")
    teacher = None
    if teacher_username:
        teacher = get_user_model().objects.filter(username=teacher_username).first()
        if teacher is None:
            raise ClassroomFormError(f"没有找到账号 {teacher_username}，请先在后台建好老师账号，或留空以后再授权")
        if Student.objects.filter(web_user=teacher).exists():
            raise ClassroomFormError(f"账号 {teacher_username} 是学生账号，不能设为老师")
    try:
        with transaction.atomic():
            classroom = create_classroom(
                name, prefix, actor=actor.get_username(),
                summary=f"在网站新建班级「{name}」" + (f"，老师 {teacher_username}" if teacher else ""),
            )
            if teacher is not None:
                ClassRole.objects.create(classroom=classroom, web_user=teacher, role=ClassRole.ROLE_TEACHER)
    except (ValueError, IntegrityError) as exc:  # 并发时前缀被抢先使用
        raise ClassroomFormError(f"编号前缀 {prefix} 已被其他班级使用，请换一个") from exc
    return classroom


def generate_password() -> str:
    """随机初始密码：10 位，至少一个字母、一个数字。"""
    while True:
        password = "".join(secrets.choice(PASSWORD_ALPHABET) for _ in range(PASSWORD_LENGTH))
        if any(c.isdigit() for c in password) and any(c.isalpha() for c in password):
            return password


def open_student_accounts(*, actor, classroom) -> AccountReport:
    """给本班还没有账号的在册同学开通账号（用户名 = 学号）。重复执行只处理新增的同学。"""
    try:
        return _open_student_accounts(actor, classroom)
    except (IntegrityError, OperationalError) as exc:
        # 多半是重复点击：另一次请求正在开通同一批同学。整批回滚，不会出现“建了账号却没人看到密码”
        raise AccountError("有另一次开通正在进行，请稍后刷新名册查看；没拿到初始密码的同学可以点“重置密码”。") from exc


def _open_student_accounts(actor, classroom) -> AccountReport:
    user_model = get_user_model()
    validate_username = UnicodeUsernameValidator()
    report = AccountReport()
    with transaction.atomic():
        members = (
            Membership.objects.select_for_update()
            .filter(classroom=classroom, active=True, student__web_user__isnull=True)
            .select_related("student")
            .order_by("student__student_no")
        )
        for membership in members:
            student = Student.objects.select_for_update().get(pk=membership.student_id)
            if student.web_user_id is not None:  # 并发时别人刚开通
                continue
            username = student.student_no.strip()
            try:
                validate_username(username)
            except ValidationError:
                report.skipped.append((student.student_no, student.name, "学号里有空格或特殊字符，不能直接做用户名，请到后台手动开通"))
                continue
            if len(username) > 150:
                report.skipped.append((student.student_no, student.name, "学号太长，不能做用户名"))
                continue
            if user_model.objects.filter(username__iexact=username).exists():
                report.skipped.append((student.student_no, student.name, f"用户名 {username} 已被其他账号使用，请到后台核对后手动关联"))
                continue
            password = generate_password()
            user = user_model.objects.create_user(username=username, password=password,
                                                  first_name=student.name[:150])
            student.web_user = user
            student.save(update_fields=["web_user"])
            report.opened.append(OpenedAccount(student.student_no, student.name, username, password))
        if report.opened or report.skipped:
            AuditEvent.objects.create(
                actor=actor.get_username(), classroom=classroom, action="roster.open_accounts",
                object_ref=classroom.short_prefix,
                summary=f"开通学生账号 {len(report.opened)} 个，跳过 {len(report.skipped)} 个",
            )
    return report


def reset_student_password(*, actor, classroom, student_id) -> OpenedAccount:
    """重置本班在册同学的密码，返回新的初始密码（只显示一次）。

    只能重置“纯学生账号”：账号挂着老师/学委角色、或是管理员、员工账号时拒绝，
    避免老师借学生名册改掉别人的老师或管理员密码。
    """
    membership = (
        Membership.objects.filter(classroom=classroom, active=True, student_id=student_id)
        .select_related("student__web_user").first()
    )
    if membership is None or membership.student.web_user is None:
        raise AccountError("这位同学不在本班名册里，或者还没有开通账号")
    user = membership.student.web_user
    if user.is_superuser or user.is_staff or ClassRole.objects.filter(web_user=user).exists():
        raise AccountError("这个账号同时是老师、学委或管理员账号，请到后台修改密码")
    password = generate_password()
    with transaction.atomic():
        user.set_password(password)
        user.save(update_fields=["password"])
        AuditEvent.objects.create(
            actor=actor.get_username(), classroom=classroom, action="roster.reset_password",
            object_ref=membership.student.student_no,
            summary=f"重置 {membership.student.student_no} 的登录密码",
        )
    return OpenedAccount(membership.student.student_no, membership.student.name, user.get_username(), password)
