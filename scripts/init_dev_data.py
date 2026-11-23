"""本地开发环境初始化：创建演示数据（可重复执行，幂等）。

用法：在 server/ 目录执行
    python ../scripts/init_dev_data.py

创建内容：
- 系统管理员 admin（密码 admin2026local，仅本地演示）
- 两班演示数据：物流一班(WL) / 计算机二班(JS)、名册、网站发布人

演示密码必须通过 Django 密码校验器，脚本内置验证，不满足直接退出。
已有用户不会被修改密码。
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "server"))

import django  # noqa: E402

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django.setup()

from django.contrib.auth.models import User  # noqa: E402
from django.contrib.auth.password_validation import validate_password  # noqa: E402
from django.core.exceptions import ValidationError  # noqa: E402

from apps.roster.csv_import import commit_roster, parse_roster_csv  # noqa: E402
from apps.roster.models import ClassRole, Classroom  # noqa: E402

ADMIN_PASSWORD = "admin2026local"
DEMO_PASSWORD = "demo2026local"


def checked_password(password: str, username: str) -> str:
    try:
        validate_password(password, user=User(username=username))
    except ValidationError as exc:
        raise SystemExit(f"演示账号 {username} 的密码不满足安全规则：{'; '.join(exc.messages)}") from exc
    return password


FIXTURES = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "fixtures", "two_classes"
)


def ensure_superuser():
    if not User.objects.filter(username="admin").exists():
        User.objects.create_superuser("admin", password=checked_password(ADMIN_PASSWORD, "admin"))
        print(f"[OK] 系统管理员 admin 已创建（密码 {ADMIN_PASSWORD}，仅本地演示）")
    else:
        print("[SKIP] 管理员已存在")


def ensure_classroom(name, prefix):
    classroom, created = Classroom.objects.get_or_create(
        short_prefix=prefix, defaults={"name": name}
    )
    if created:
        print(f"[OK] 班级 {name}({prefix}) 已创建")
    else:
        print(f"[SKIP] 班级 {name}({prefix}) 已存在")
    return classroom


def ensure_roster(classroom, csv_name):
    csv_path = os.path.join(FIXTURES, csv_name)
    preview = parse_roster_csv(open(csv_path, encoding="utf-8").read())
    if preview["errors"]:
        print(f"[WARN] {csv_name} 预览有问题：{preview['errors']}")
        return
    commit_roster(classroom, preview["rows"])
    print(f"[OK] {csv_name} 名册已导入（{len(preview['rows'])} 人）")


def ensure_web_users(class_a, class_b):
    for username, classroom, role in (
        ("owner_a", class_a, ClassRole.ROLE_TEACHER),
        ("owner_b", class_b, ClassRole.ROLE_TEACHER),
        ("teacher_a", class_a, ClassRole.ROLE_MONITOR),
    ):
        user, created = User.objects.get_or_create(username=username)
        if created:
            user.set_password(checked_password(DEMO_PASSWORD, username))
            user.save()
            print(f"[OK] 网站用户 {username} 已创建（密码 {DEMO_PASSWORD}）")
        ClassRole.objects.get_or_create(classroom=classroom, web_user=user, role=role)
    print("[OK] 角色已就绪（owner_a/owner_b/teacher_a）")


def main():
    ensure_superuser()
    class_a = ensure_classroom("物流一班", "WL")
    class_b = ensure_classroom("计算机二班", "JS")
    ensure_roster(class_a, "roster_a.csv")
    ensure_roster(class_b, "roster_b.csv")
    ensure_web_users(class_a, class_b)
    print("\n初始化完成。")
    print(f"  网站登录：admin / {ADMIN_PASSWORD}（管理员）或 owner_a / {DEMO_PASSWORD}（班级负责人）")


if __name__ == "__main__":
    main()