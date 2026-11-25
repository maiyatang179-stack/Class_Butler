"""本地开发环境初始化：创建演示数据（可重复执行，幂等）。

用法：在 server/ 目录执行
    python ../scripts/init_dev_data.py

创建内容：
- 1 个管理员、2 位老师、2 位学委、10 名学生账号、2 个班级（物流一班/计算机二班）
- 林班主任同时管理两个班，演示“管多个班要先选班”
- 物流一班有长期小组方案（部分已分组、部分未分组）
- 六类演示通知：交作业（进行中）、集合（进行中、有人回执“我会到场”）、
  已逾期且有人未完成、学委代老师发布、按小组发、临时组队（自选、截止在未来）

幂等规则：已存在的数据按自然键跳过，不重复创建，也不修改已有用户的密码。
账号显示名写入 first_name（已存在且为空则补写，非空不改写，密码三态语义不变）。
演示账号写入 %LOCALAPPDATA%\\ClassButler\\网站演示账号.txt（可用环境变量
CLASS_DEMO_ACCOUNT_FILE 覆盖路径）；账号文件为合并写入：原有账号行
（含 campus_* 等无关账号）原样保留，仅把新账号追加在末尾。已有账号
文件中记录的密码继续沿用，保证文件与数据库一致。脚本不会在终端或
日志里输出任何密码。
"""

import os
import secrets
import string
import sys
from datetime import timedelta

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "server"))

import django  # noqa: E402

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django.setup()

from django.contrib.auth.models import User  # noqa: E402
from django.contrib.auth.password_validation import validate_password  # noqa: E402
from django.core.exceptions import ValidationError  # noqa: E402
from django.utils import timezone  # noqa: E402

from apps.notices.models import Assignment, Notice, NoticeRevision  # noqa: E402
from apps.roster.csv_import import commit_roster, parse_roster_csv  # noqa: E402
from apps.roster.models import ClassRole, Classroom, Membership, Student, Team, TeamMember, TeamPlan  # noqa: E402
from apps.roster.teams import create_temp_plan  # noqa: E402
from apps.workflows.publish_notice import PublishError, PublishItem, publish_notice  # noqa: E402

ADMIN_USERNAME = "admin"
ADMIN_DISPLAY = "管理员"
UNKNOWN_PASSWORD = "（未记录，沿用创建时的密码）"

ACCOUNT_TITLE = "本机班务网站演示账号"
ACCOUNT_COLUMNS = ("显示名", "用户名", "密码", "角色")

FIXTURES = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "fixtures", "two_classes"
)

STAFF = [
    # (显示名, 用户名, 文件角色列, 班级前缀与 ClassRole)
    ("林班主任", "lin_laoshi", "老师", (("WL", ClassRole.ROLE_TEACHER), ("JS", ClassRole.ROLE_TEACHER))),
    ("魏老师", "wei_laoshi", "老师", (("JS", ClassRole.ROLE_TEACHER),)),
    ("陈班长", "chen_xuewei", "学委", (("WL", ClassRole.ROLE_MONITOR),)),
    ("赵学委", "zhao_xuewei", "学委", (("JS", ClassRole.ROLE_MONITOR),)),
]

STUDENTS = [
    # (显示名, 用户名, 学号)
    ("张一", "zhang_yi", "S001"),
    ("李二", "li_er", "S002"),
    ("王三", "wang_san", "S003"),
    ("赵四", "zhao_si", "S004"),
    ("钱五", "qian_wu", "S005"),
    ("孙一", "js_sun_yi", "S101"),
    ("李小二", "js_li_er", "S102"),
    ("周三", "js_zhou_san", "S103"),
    ("吴四", "js_wu_si", "S104"),
    ("周跨", "zhou_tongxue", "X001"),
]

PLAN_TITLE = "课堂小组"
TEMP_PLAN_TITLE = "实验结对"


def _default_account_file() -> str:
    local = os.environ.get("LOCALAPPDATA")
    if not local:
        raise SystemExit("未找到 LOCALAPPDATA 环境变量，无法定位演示账号文件目录。")
    return os.path.join(local, "ClassButler", "网站演示账号.txt")


def _read_raw_lines(path: str) -> list[str]:
    """读账号文件的全部原始行（自动去 BOM、兼容任意行尾）；不存在返回空列表。"""
    try:
        with open(path, encoding="utf-8-sig") as fh:
            return fh.read().splitlines()
    except OSError:
        return []


def _username_of(line: str) -> str | None:
    """取数据行第 2 列用户名；列数不足时返回 None（合并键判据宽于密码判据）。"""
    parts = line.split()
    return parts[1] if len(parts) >= 2 else None


def _load_account_rows(path: str) -> dict:
    """解析已有账号文件，返回 用户名 → 密码明文 映射（无记录的行跳过）。"""
    mapping: dict = {}
    for line in _read_raw_lines(path)[2:]:
        parts = line.split()
        if len(parts) < 3 or parts[2] == UNKNOWN_PASSWORD:
            continue
        mapping[parts[1]] = parts[2]
    return mapping


def _random_password(length: int = 16) -> str:
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(length))


def _generate_valid_password(username: str) -> str:
    for _ in range(8):
        password = _random_password()
        try:
            validate_password(password, user=User(username=username))
        except ValidationError:
            continue
        return password
    raise SystemExit(f"演示账号 {username} 的随机密码多次未通过安全校验，请重试。")


def ensure_user(username: str, display: str, old_passwords: dict):
    """三态处理：新建（随机密码+写显示名）/ 已存在且文件有记录（沿用）/
    已存在无记录（占位）。已存在且 first_name 为空时补写显示名（非空不改写），
    update_fields 白名单保证补名写库不可能触碰密码字段。"""
    user = User.objects.filter(username=username).first()
    if user is None:
        password = _generate_valid_password(username)
        user = User.objects.create_user(
            username=username, password=password, first_name=display
        )
        print(f"[OK] 账号 {display}（{username}）已创建")
        return user, password
    if not user.first_name.strip():
        user.first_name = display
        user.save(update_fields=["first_name"])
        print(f"[OK] 账号 {username} 显示名已补写")
    password = old_passwords.get(username)
    if password is None:
        print(f"[SKIP] 账号 {username} 已存在（密码沿用创建时的设置）")
        password = UNKNOWN_PASSWORD
    else:
        print(f"[SKIP] 账号 {username} 已存在")
    return user, password


def ensure_superuser(old_passwords: dict) -> str:
    user = User.objects.filter(username=ADMIN_USERNAME).first()
    if user is None:
        password = _generate_valid_password(ADMIN_USERNAME)
        User.objects.create_superuser(
            ADMIN_USERNAME, password=password, first_name=ADMIN_DISPLAY
        )
        print("[OK] 系统管理员 admin 已创建")
        return password
    if not user.first_name.strip():
        user.first_name = ADMIN_DISPLAY
        user.save(update_fields=["first_name"])
        print("[OK] 管理员显示名已补写")
    password = old_passwords.get(ADMIN_USERNAME)
    if password is None:
        print("[SKIP] 管理员已存在（密码沿用创建时的设置）")
        return UNKNOWN_PASSWORD
    print("[SKIP] 管理员已存在")
    return password


def ensure_classroom(name: str, prefix: str) -> Classroom:
    classroom, created = Classroom.objects.get_or_create(
        short_prefix=prefix, defaults={"name": name}
    )
    if created:
        print(f"[OK] 班级 {name}（{prefix}）已创建")
    else:
        print(f"[SKIP] 班级 {name}（{prefix}）已存在")
    return classroom


def ensure_roster(classroom: Classroom, csv_name: str) -> None:
    csv_path = os.path.join(FIXTURES, csv_name)
    preview = parse_roster_csv(open(csv_path, encoding="utf-8").read())
    if preview["errors"]:
        print(f"[WARN] {csv_name} 预览有问题：{preview['errors']}")
        return
    if Student.objects.filter(student_no__in=[r["student_no"] for r in preview["rows"]]).count() == len(
        preview["rows"]
    ) and Membership.objects.filter(
        classroom=classroom,
        student__student_no__in=[r["student_no"] for r in preview["rows"]],
        active=True,
    ).count() == len(preview["rows"]):
        print(f"[SKIP] {csv_name} 名册已导入")
        return
    commit_roster(classroom, preview["rows"])
    print(f"[OK] {csv_name} 名册已导入（{len(preview['rows'])} 人）")


def ensure_student_accounts(old_passwords: dict):
    rows = []
    for display, username, student_no in STUDENTS:
        user, password = ensure_user(username, display, old_passwords)
        student = Student.objects.filter(student_no=student_no).first()
        if student is not None and student.web_user is None:
            student.web_user = user
            student.save(update_fields=["web_user"])
        rows.append((display, username, password, "学生"))
    return rows


def ensure_staff_accounts(old_passwords: dict, classrooms: dict):
    rows = []
    users = {}
    created_roles = 0
    for display, username, role_label, classroles in STAFF:
        user, password = ensure_user(username, display, old_passwords)
        for prefix, role in classroles:
            _, created = ClassRole.objects.get_or_create(
                classroom=classrooms[prefix], web_user=user, role=role
            )
            created_roles += int(created)
        rows.append((display, username, password, role_label))
        users[username] = user
    if created_roles:
        print(f"[OK] 老师与学委角色已就绪（新增 {created_roles} 条，林班主任管理两个班）")
    else:
        print("[SKIP] 老师与学委角色均已存在")
    return rows, users


def ensure_team_plan(class_a: Classroom):
    """A 班长期小组方案：张一/李二在第一组，王三在第二组，赵四/钱五不分组。"""
    plan = TeamPlan.objects.filter(
        classroom=class_a, scope=TeamPlan.SCOPE_CLASS, title=PLAN_TITLE
    ).first()
    if plan is None:
        if TeamPlan.objects.filter(
            classroom=class_a, scope=TeamPlan.SCOPE_CLASS, active=True
        ).exists():
            print("[SKIP] 物流一班已有其他长期小组方案，跳过演示分组")
            return None
        plan = TeamPlan.objects.create(
            classroom=class_a, title=PLAN_TITLE, mode=TeamPlan.MODE_FIXED
        )
        print(f"[OK] 长期小组方案「{PLAN_TITLE}」已创建")
    else:
        print(f"[SKIP] 长期小组方案「{PLAN_TITLE}」已存在")
    team1, _ = Team.objects.get_or_create(plan=plan, name="第一组", defaults={"sort": 0})
    team2, _ = Team.objects.get_or_create(plan=plan, name="第二组", defaults={"sort": 1})
    placed = 0
    for student_no, team in (("S001", team1), ("S002", team1), ("S003", team2)):
        membership = Membership.objects.filter(
            classroom=class_a, student__student_no=student_no, active=True
        ).first()
        if membership is None:
            continue
        _, created = TeamMember.objects.get_or_create(
            plan=plan, membership=membership, defaults={"team": team}
        )
        placed += int(created)
    if placed:
        print("[OK] 小组落位完成（张一/李二在第一组，王三在第二组，赵四/钱五未分组）")
    else:
        print("[SKIP] 小组落位已存在（张一/李二在第一组，王三在第二组，赵四/钱五未分组）")
    return plan


def _notice_exists(classroom: Classroom, title: str, audience_label: str) -> bool:
    return NoticeRevision.objects.filter(
        notice__classroom=classroom, title=title, audience_label=audience_label
    ).exists()


def _publish_if_absent(classroom, author, *, title, template, due_at, audience_type="class",
                       audience_label="", remind_before_minutes=None, location=None,
                       on_behalf_of=None, notice_team_plan=None, evidence=""):
    if _notice_exists(classroom, title, audience_label):
        print(f"[SKIP] 通知「{title}」已存在")
        return None
    item = PublishItem(
        title=title,
        audience_type=audience_type,
        audience_label=audience_label,
        due_at=due_at,
        remind_before_minutes=remind_before_minutes,
        evidence=evidence or f"演示数据：{title}",
        location=location,
    )
    try:
        notice = publish_notice(
            classroom=classroom,
            author=author,
            item=item,
            template=template,
            details={"location": location} if location else None,
            on_behalf_of=on_behalf_of,
            notice_team_plan=notice_team_plan,
        )
    except PublishError as exc:
        print(f"[SKIP] 通知「{title}」未能创建：{exc.message}")
        return None
    print(f"[OK] 通知「{title}」已发布（{notice.short_code}）")
    return notice


def _set_ack(notice: Notice, student_no: str, now) -> None:
    Assignment.objects.filter(
        notice=notice, student__student_no=student_no, ack_at__isnull=True, revoked_at__isnull=True
    ).update(ack_at=now)


def _set_done(notice: Notice, student_no: str, now) -> None:
    Assignment.objects.filter(
        notice=notice, student__student_no=student_no, done_at__isnull=True, revoked_at__isnull=True
    ).update(done_at=now)


def ensure_notices(class_a: Classroom, class_b: Classroom, users: dict):
    now = timezone.now()

    notice = _publish_if_absent(
        class_a, users["lin_laoshi"],
        title="交实训报告", template="homework",
        due_at=now + timedelta(days=2), remind_before_minutes=120,
    )

    gathering = _publish_if_absent(
        class_a, users["lin_laoshi"],
        title="周五操场集合", template="gathering",
        due_at=now + timedelta(days=3), location="操场",
    )
    if gathering is not None:
        _set_ack(gathering, "S001", now)
        print("[OK] 集合回执已补写（张一：我会到场）")

    overdue = _publish_if_absent(
        class_a, users["lin_laoshi"],
        title="交上周实验作业", template="homework",
        due_at=now - timedelta(days=1),
    )
    if overdue is not None:
        _set_done(overdue, "S002", now)
        _set_done(overdue, "S003", now)
        print("[OK] 逾期作业完成状态已补写（李二/王三已完成，其余未完成）")

    _publish_if_absent(
        class_a, users["chen_xuewei"],
        title="交班级日志", template="homework",
        due_at=now + timedelta(days=4), on_behalf_of=users["lin_laoshi"],
    )

    _publish_if_absent(
        class_a, users["lin_laoshi"],
        title="第一组课堂展示准备", template="homework",
        due_at=now + timedelta(days=2),
        audience_type="group", audience_label="第一组",
    )

    temp_plan = TeamPlan.objects.filter(
        classroom=class_b, scope=TeamPlan.SCOPE_NOTICE, title=TEMP_PLAN_TITLE
    ).first()
    if temp_plan is None:
        temp_plan = create_temp_plan(
            class_b, TEMP_PLAN_TITLE, team_size=2, mode=TeamPlan.MODE_SELF,
            join_deadline=now + timedelta(days=2),
        )
        print(f"[OK] 临时组队方案「{TEMP_PLAN_TITLE}」已创建")
    else:
        print(f"[SKIP] 临时组队方案「{TEMP_PLAN_TITLE}」已存在")
    _publish_if_absent(
        class_b, users["wei_laoshi"],
        title="实验结对分组", template="homework",
        due_at=now + timedelta(days=2), notice_team_plan=temp_plan,
    )
    return notice


def write_account_file(path: str, rows) -> int:
    """合并写入账号文件：原有行（含无关账号、空行、残缺行）原样保留，
    仅把用户名未出现在原文件中的新账号行追加在末尾。返回追加行数。
    """
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    raw = _read_raw_lines(path)
    if len(raw) < 2:
        head = [ACCOUNT_TITLE, "  ".join(ACCOUNT_COLUMNS)]
        kept: list[str] = []
        known_usernames: set = set()
    else:
        head = raw[:2]
        kept = raw[2:]
        known_usernames = {
            username for username in (_username_of(line) for line in kept)
            if username is not None
        }
    added = ["  ".join(row) for row in rows if row[1] not in known_usernames]
    lines = head + kept + added
    content = "\r\n".join(lines) + "\r\n"
    try:
        with open(path, "w", encoding="utf-8-sig", newline="") as fh:
            fh.write(content)
    except OSError as exc:
        raise SystemExit(f"演示账号文件写入失败：{exc}") from exc
    return len(added)


def main(account_file=None) -> None:
    path = account_file or os.environ.get("CLASS_DEMO_ACCOUNT_FILE") or _default_account_file()
    old_passwords = _load_account_rows(path)

    admin_password = ensure_superuser(old_passwords)
    rows = [(ADMIN_DISPLAY, ADMIN_USERNAME, admin_password, "管理员")]

    class_a = ensure_classroom("物流一班", "WL")
    class_b = ensure_classroom("计算机二班", "JS")
    classrooms = {"WL": class_a, "JS": class_b}
    ensure_roster(class_a, "roster_a.csv")
    ensure_roster(class_b, "roster_b.csv")

    rows += ensure_student_accounts(old_passwords)
    staff_rows, users = ensure_staff_accounts(old_passwords, classrooms)
    rows += staff_rows

    ensure_team_plan(class_a)
    ensure_notices(class_a, class_b, users)

    added = write_account_file(path, rows)
    if added:
        print(f"[OK] 演示账号文件已合并（追加 {added} 行，原有账号行已保留）")
    else:
        print("[SKIP] 演示账号文件无需追加")
    print("\n初始化完成。")
    print(f"演示账号文件：{path}")


if __name__ == "__main__":
    main()