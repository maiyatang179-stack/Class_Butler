"""本地开发环境初始化：创建演示数据（可重复执行，幂等）。

用法：在 server/ 目录执行
    python ../scripts/init_dev_data.py

创建内容：
- 系统管理员 admin（密码 admin2026local，仅本地演示）
- 班级账号 campus_bot（机器令牌 dev-gateway-token，供 gateway fake 模式使用）
- 两班演示数据：物流一班(WL) / 计算机二班(JS)、名册、群绑定、发布人、联系人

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

from apps.gateway_api.auth import hash_token  # noqa: E402
from apps.roster import services as roster_services  # noqa: E402
from apps.roster.csv_import import commit_roster, parse_roster_csv  # noqa: E402
from apps.roster.models import BotAccount, ClassRole, Classroom, Membership  # noqa: E402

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


def ensure_bot():
    bot, created = BotAccount.objects.get_or_create(
        bot_key="campus_bot",
        defaults={
            "token_hash": hash_token("dev-gateway-token"),
            "account_fingerprint": "dev-fingerprint",
        },
    )
    if created:
        print("[OK] 班级账号 campus_bot 已创建（机器令牌 dev-gateway-token）")
    else:
        bot.token_hash = hash_token("dev-gateway-token")
        bot.account_fingerprint = "dev-fingerprint"
        bot.paused = False
        bot.save()
        print("[OK] 班级账号 campus_bot 已重置")
    return bot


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


def ensure_binding(bot, classroom, room_key, room_name):
    binding = classroom.roombinding_set.filter(bot=bot, room_key=room_key).first()
    if binding and binding.active:
        print(f"[SKIP] 群 {room_key} 已绑定 {classroom.name}")
        return
    roster_services.bind_room(bot, room_key, room_name, classroom, actor="init-script")
    print(f"[OK] 群 {room_key} 已绑定 {classroom.name}")


def ensure_roles(bot, classroom, sender_key):
    ClassRole.objects.get_or_create(
        classroom=classroom, bot=bot, sender_key=sender_key, role=ClassRole.ROLE_PUBLISHER
    )


def ensure_web_users(bot, class_a, class_b):
    for username, classroom, role in (
        ("owner_a", class_a, ClassRole.ROLE_OWNER),
        ("owner_b", class_b, ClassRole.ROLE_OWNER),
        ("teacher_a", class_a, ClassRole.ROLE_PUBLISHER),
    ):
        user, created = User.objects.get_or_create(username=username)
        if created:
            user.set_password(checked_password(DEMO_PASSWORD, username))
            user.save()
            print(f"[OK] 网站用户 {username} 已创建（密码 {DEMO_PASSWORD}）")
        ClassRole.objects.get_or_create(classroom=classroom, web_user=user, role=role)
    ensure_roles(bot, class_a, "teacher_03")
    ensure_roles(bot, class_b, "teacher_b1")
    print("[OK] 角色已就绪（owner_a/owner_b/teacher_a + 群内 teacher_03/teacher_b1）")


def ensure_contacts(bot, classroom):
    count = 0
    for membership in Membership.objects.filter(classroom=classroom, active=True).select_related("student"):
        contact_key = f"contact_{membership.student.student_no.lower()}"
        try:
            roster_services.confirm_contact_binding(bot, contact_key, membership.student, verified_by="init-script")
            count += 1
        except ValueError:
            pass
    print(f"[OK] {classroom.name} 联系人绑定 {count} 人")


def main():
    ensure_superuser()
    bot = ensure_bot()
    class_a = ensure_classroom("物流一班", "WL")
    class_b = ensure_classroom("计算机二班", "JS")
    ensure_roster(class_a, "roster_a.csv")
    ensure_roster(class_b, "roster_b.csv")
    ensure_binding(bot, class_a, "room_a", "物流一班群")
    ensure_binding(bot, class_b, "room_b", "计算机二班群")
    ensure_web_users(bot, class_a, class_b)
    ensure_contacts(bot, class_a)
    ensure_contacts(bot, class_b)
    print("\n初始化完成。")
    print(f"  网站登录：admin / {ADMIN_PASSWORD}（管理员）或 owner_a / {DEMO_PASSWORD}（班级负责人）")
    print("  网关启动（另开终端）：set GATEWAY_TOKEN=dev-gateway-token && set BOT_KEY=campus_bot && set ADAPTER_MODE=fake && python -m class_gateway")


if __name__ == "__main__":
    main()