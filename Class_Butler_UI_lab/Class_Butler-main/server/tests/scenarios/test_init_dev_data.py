"""init_dev_data.py 演示数据脚本测试：幂等、数据形状、账号文件与密码保密。"""

import sys
from datetime import timedelta
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts import init_dev_data  # noqa: E402

ACCOUNT_FILENAME = "accounts.txt"


def _run(main_kw=None):
    return init_dev_data.main(**(main_kw or {}))


@pytest.fixture
def account_file(tmp_path):
    return tmp_path / ACCOUNT_FILENAME


def _parse_account_rows(path):
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    return lines[0], lines[1].split(), [line.split() for line in lines[2:]]


MODELS = (
    "User",
    "Classroom",
    "Student",
    "Membership",
    "ClassRole",
    "TeamPlan",
    "Team",
    "TeamMember",
    "Notice",
    "NoticeRevision",
    "Assignment",
    "DirectMessage",
)


def _counts():
    from django.contrib.auth.models import User

    from apps.chat.models import DirectMessage
    from apps.notices.models import Assignment, Notice, NoticeRevision
    from apps.roster.models import (
        ClassRole,
        Classroom,
        Membership,
        Student,
        Team,
        TeamMember,
        TeamPlan,
    )

    models = {
        "User": User,
        "Classroom": Classroom,
        "Student": Student,
        "Membership": Membership,
        "ClassRole": ClassRole,
        "TeamPlan": TeamPlan,
        "Team": Team,
        "TeamMember": TeamMember,
        "Notice": Notice,
        "NoticeRevision": NoticeRevision,
        "Assignment": Assignment,
        "DirectMessage": DirectMessage,
    }
    return {name: models[name].objects.count() for name in MODELS}


class TestInitDevDataIdempotent:
    def test_two_runs_on_empty_database_are_idempotent(self, db, frozen_now, account_file, capsys):
        _run({"account_file": account_file})
        first = _counts()
        _run({"account_file": account_file})
        second = _counts()
        assert second == first
        capsys.readouterr()

    def test_second_run_prints_skip_for_all_steps(self, db, frozen_now, account_file, capsys):
        _run({"account_file": account_file})
        capsys.readouterr()
        _run({"account_file": account_file})
        out = capsys.readouterr().out
        assert "[OK]" not in out
        assert out.count("[SKIP]") >= 15


class TestInitDevDataShape:
    def test_demo_data_shape_roles_and_classes(self, db, frozen_now, account_file):
        from django.contrib.auth.models import User

        from apps.roster.models import ClassRole, Classroom, Membership

        _run({"account_file": account_file})
        assert User.objects.filter(is_superuser=True).count() == 1
        lin = User.objects.get(username="lin_laoshi")
        classrooms = {c.short_prefix: c for c in Classroom.objects.all()}
        assert set(classrooms) == {"WL", "JS"}
        teachers = {
            c["classroom__short_prefix"]
            for c in ClassRole.objects.filter(web_user=lin, role=ClassRole.ROLE_TEACHER).values(
                "classroom__short_prefix"
            )
        }
        assert teachers == {"WL", "JS"}
        for prefix in ("WL", "JS"):
            assert ClassRole.objects.filter(
                classroom=classrooms[prefix], role=ClassRole.ROLE_TEACHER
            ).count() >= 1
            assert ClassRole.objects.filter(
                classroom=classrooms[prefix], role=ClassRole.ROLE_MONITOR
            ).count() == 1
            assert (
                Membership.objects.filter(
                    classroom=classrooms[prefix], active=True
                ).count()
                >= 4
            )
        bound = Membership.objects.filter(
            classroom__short_prefix="WL", active=True, student__web_user__isnull=False
        ).count()
        bound_js = Membership.objects.filter(
            classroom__short_prefix="JS", active=True, student__web_user__isnull=False
        ).count()
        assert bound >= 4 and bound_js >= 4
        assert bound + bound_js >= 8

    def test_long_term_team_plan_partial_grouping(self, db, frozen_now, account_file):
        from apps.roster.models import Classroom, Membership, TeamMember, TeamPlan

        _run({"account_file": account_file})
        class_a = Classroom.objects.get(short_prefix="WL")
        plan = TeamPlan.objects.filter(
            classroom=class_a, scope=TeamPlan.SCOPE_CLASS, active=True
        ).get()
        assert plan.mode == TeamPlan.MODE_FIXED
        teams = {t.name for t in plan.team_set.all()}
        assert teams == {"第一组", "第二组"}
        members = TeamMember.objects.filter(plan=plan)
        assert members.count() == 3

        def grouped(student_no):
            return Membership.objects.filter(
                classroom=class_a, student__student_no=student_no
            ).first() in [m.membership for m in members]

        assert grouped("S001") and grouped("S002") and grouped("S003")
        assert not grouped("S004") and not grouped("S005")

    def test_notice_scenarios_covered(self, db, frozen_now, account_file):
        from django.contrib.auth.models import User
        from django.utils import timezone

        from apps.chat.models import DirectMessage
        from apps.notices.models import Assignment, Notice
        from apps.roster.models import TeamPlan

        now = timezone.now()
        _run({"account_file": account_file})

        homework = Notice.objects.filter(
            classroom__short_prefix="WL",
            noticerevision__title="交实训报告",
            noticerevision__revision=1,
        ).get()
        assert homework.current_revision == 1
        assert homework.assignment_set.count() >= 4
        assert homework.noticerevision_set.get(revision=1).due_at > now

        gathering = Notice.objects.filter(
            classroom__short_prefix="WL", noticerevision__title="操场集合"
        ).get()
        assert gathering.template == "gathering"
        assert Assignment.objects.filter(
            notice=gathering, student__student_no="S001", ack_at__isnull=False
        ).exists()
        gathering_rev = gathering.noticerevision_set.get(revision=1)
        assert gathering_rev.due_at == now + timedelta(days=3)

        overdue = Notice.objects.filter(
            classroom__short_prefix="WL", noticerevision__title="交上周实验作业"
        ).get()
        assert overdue.noticerevision_set.get(revision=1).due_at < now
        overdue_rows = overdue.assignment_set.filter(revoked_at__isnull=True)
        assert overdue_rows.filter(done_at__isnull=False).count() == 2
        assert overdue_rows.filter(done_at__isnull=True).exists()

        lin = User.objects.get(username="lin_laoshi")
        chen = User.objects.get(username="chen_xuewei")
        delegated = Notice.objects.filter(noticerevision__title="交班级日志").get()
        assert delegated.published_by == chen
        assert delegated.on_behalf_of == lin

        group_notice = Notice.objects.filter(noticerevision__title="第一组课堂展示准备").get()
        assert group_notice.noticerevision_set.get(revision=1).audience_label == "第一组"
        assert group_notice.assignment_set.count() == 2

        temp = TeamPlan.objects.filter(
            classroom__short_prefix="JS", scope=TeamPlan.SCOPE_NOTICE
        ).get()
        assert temp.mode == TeamPlan.MODE_SELF
        assert temp.join_deadline > now
        assert Notice.objects.filter(team_plan=temp).exists()
        assert DirectMessage.objects.filter(classroom__short_prefix="JS").count() >= 4


class TestAccountFile:
    def test_account_file_format_and_password_valid(self, db, frozen_now, account_file):
        from django.contrib.auth.models import User

        _run({"account_file": account_file})
        title, header, data = _parse_account_rows(account_file)
        assert title == "本机班务网站演示账号"
        assert header == ["显示名", "用户名", "密码", "角色"]
        assert len(data) == 15
        roles = [row[3] for row in data]
        assert roles.count("管理员") == 1
        assert roles.count("老师") == 2
        assert roles.count("学委") == 2
        assert roles.count("学生") == 10
        for _display, username, password, _role in data:
            user = User.objects.get(username=username)
            assert user.check_password(password)

    def test_no_password_leak_in_output(self, db, frozen_now, account_file, capsys):
        _run({"account_file": account_file})
        out = capsys.readouterr().out
        _, _, data = _parse_account_rows(account_file)
        for row in data:
            assert row[2] not in out

    def test_account_file_path_from_env(self, db, frozen_now, tmp_path, monkeypatch):
        target = tmp_path / "env" / ACCOUNT_FILENAME
        monkeypatch.setenv("CLASS_DEMO_ACCOUNT_FILE", str(target))
        init_dev_data.main()
        assert target.exists()

_FOREIGN_CONTENT = (
    "本机班务网站演示账号\r\n"
    "显示名  用户名  密码  角色\r\n"
    "林老师  campus_teacher  c-teacher-pw  老师\r\n"
    "陈学委  campus_rep  c-rep-pw\r\n"
    "周同学  campus_student  c-student-pw  学生\r\n"
    "\r\n"
    "这行不完整\r\n"
)


def _seed_foreign_account_file(path, extra_line=None):
    content = _FOREIGN_CONTENT
    if extra_line is not None:
        content = content + extra_line
    path.write_bytes(content.encode("utf-8-sig"))


class TestAccountFileMerge:
    def test_merge_preserves_unrelated_account_lines(self, db, frozen_now, account_file):
        _seed_foreign_account_file(account_file)
        _run({"account_file": account_file})
        text = account_file.read_text(encoding="utf-8-sig")
        lines = text.splitlines()
        assert "林老师  campus_teacher  c-teacher-pw  老师" in lines
        assert "陈学委  campus_rep  c-rep-pw" in lines
        assert "周同学  campus_student  c-student-pw  学生" in lines
        assert "这行不完整" in lines
        assert "" in lines
        body = lines[2:]
        usernames = {
            username for username in (init_dev_data._username_of(line) for line in body)
            if username is not None
        }
        demo_usernames = (
            {init_dev_data.ADMIN_USERNAME}
            | {username for _d, username, _no in init_dev_data.STUDENTS}
            | {username for _d, username, _r, _c in init_dev_data.STAFF}
        )
        assert demo_usernames <= usernames, "全部演示账号行都应在文件中"
        campus_idx = [
            i for i, line in enumerate(body)
            if line.startswith(("林老师  campus", "陈学委  campus", "周同学  campus"))
        ]
        assert campus_idx and max(campus_idx) < len(body) - len(demo_usernames) + 3, (
            "campus_* 行应位于演示追加行之前"
        )

    def test_merge_keeps_existing_demo_line_unchanged_and_password_valid(
        self, db, frozen_now, account_file
    ):
        from django.contrib.auth.models import User

        _run({"account_file": account_file})
        first = _parse_account_rows(account_file)[2]
        _run({"account_file": account_file})
        second = _parse_account_rows(account_file)[2]
        assert ["  ".join(row) for row in second] == ["  ".join(row) for row in first]
        for _display, username, password, _role in second:
            assert User.objects.get(username=username).check_password(password)

    def test_merge_second_run_file_bytes_unchanged(self, db, frozen_now, account_file):
        _seed_foreign_account_file(account_file)
        _run({"account_file": account_file})
        first = account_file.read_bytes()
        _run({"account_file": account_file})
        assert account_file.read_bytes() == first

    def test_merged_account_file_display_names_unique(self, db, frozen_now, account_file):
        _seed_foreign_account_file(account_file)
        _run({"account_file": account_file})
        body = account_file.read_text(encoding="utf-8-sig").splitlines()[2:]
        names = [line.split()[0] for line in body if line.split()]
        assert len(names) == len(set(names)), f"显示名不得重复，实际 {names}"
        assert "林班主任" in names and "林老师" in names
        assert "陈班长" in names and "陈学委" in names
        assert "周跨" in names and "周同学" in names
        assert names.count("李二") == 1 and "李小二" in names

    def test_merge_placeholder_line_stays_stable(self, db, frozen_now, account_file):
        _seed_foreign_account_file(
            account_file,
            extra_line="占位  demo_ghost  （未记录，沿用创建时的密码）  学生\r\n",
        )
        _run({"account_file": account_file})
        text = account_file.read_text(encoding="utf-8-sig")
        ghost_lines = [
            line for line in text.splitlines() if "demo_ghost" in line
        ]
        assert len(ghost_lines) == 1, "占位行原样保留、不重复追加"
        assert ghost_lines[0] == "占位  demo_ghost  （未记录，沿用创建时的密码）  学生"

class TestUserFirstName:
    def test_new_users_get_display_name_in_first_name(self, db, frozen_now, account_file):
        from django.contrib.auth.models import User

        _run({"account_file": account_file})
        expected = {init_dev_data.ADMIN_USERNAME: init_dev_data.ADMIN_DISPLAY}
        expected.update({username: display for display, username, _no in init_dev_data.STUDENTS})
        expected.update({username: display for display, username, _r, _c in init_dev_data.STAFF})
        for username, display in expected.items():
            user = User.objects.get(username=username)
            assert user.first_name == display, f"{username} 的 first_name 应为 {display}"
        chen = User.objects.get(username="chen_xuewei")
        assert chen.get_full_name() == "陈班长"
        assert chen.last_name == ""

    def test_existing_user_with_empty_first_name_gets_display_backfilled(
        self, db, frozen_now, account_file
    ):
        from django.contrib.auth.models import User

        original = "Backfill-Original-2026"
        User.objects.create_user("zhang_yi", password=original)
        account_file.write_bytes(
            (
                "本机班务网站演示账号\r\n"
                "显示名  用户名  密码  角色\r\n"
                "张一  zhang_yi  ReusedPw-Not-Checked  学生\r\n"
            ).encode("utf-8-sig")
        )
        _run({"account_file": account_file})
        user = User.objects.get(username="zhang_yi")
        assert user.first_name == "张一"
        assert user.check_password(original), "补名不得改动密码"

    def test_existing_user_without_file_record_password_untouched(
        self, db, frozen_now, account_file
    ):
        from django.contrib.auth.models import User

        original = "NoRecord-Original-2026"
        User.objects.create_user("wang_san", password=original)
        _run({"account_file": account_file})
        user = User.objects.get(username="wang_san")
        assert user.first_name == "王三"
        assert user.check_password(original), "占位路径不得改动密码"
        rows = {row[1]: row for row in _parse_account_rows(account_file)[2]}
        assert rows["wang_san"][2] == init_dev_data.UNKNOWN_PASSWORD

    def test_existing_user_with_nonempty_first_name_not_overwritten(
        self, db, frozen_now, account_file
    ):
        from django.contrib.auth.models import User

        original = "NonEmpty-Original-2026"
        User.objects.create_user("lin_laoshi", password=original, first_name="测试老师")
        _run({"account_file": account_file})
        user = User.objects.get(username="lin_laoshi")
        assert user.first_name == "测试老师", "非空 first_name 不得被改写"
        assert user.get_full_name() == "测试老师"
        assert user.check_password(original), "非空保护路径不得改动密码"

    def test_admin_first_name_same_rules_as_staff(self, db, frozen_now, account_file):
        from django.contrib.auth.models import User

        original = "Admin-Original-2026"
        User.objects.create_superuser(
            init_dev_data.ADMIN_USERNAME, password=original
        )
        _run({"account_file": account_file})
        admin = User.objects.get(username=init_dev_data.ADMIN_USERNAME)
        assert admin.first_name == init_dev_data.ADMIN_DISPLAY
        assert admin.check_password(original), "admin 补名不得改动密码"

        User.objects.filter(pk=admin.pk).update(first_name="-root-")
        _run({"account_file": account_file})
        admin.refresh_from_db()
        assert admin.first_name == "-root-", "admin 非空 first_name 不得被改写"
        assert admin.check_password(original)

    def test_publish_by_text_shows_chinese_display_names(self, db, frozen_now, account_file):
        from apps.chat.models import DirectMessage
        from apps.notices.models import Notice
        from apps.workflows.direct_messages import publish_by_text

        _run({"account_file": account_file})
        notice = Notice.objects.filter(noticerevision__title="交班级日志").get()
        text = publish_by_text(notice)
        assert text == "陈班长代林班主任发布"
        assert "chen_xuewei" not in text and "lin_laoshi" not in text
        dm = DirectMessage.objects.filter(notice=notice).first()
        assert "陈班长代林班主任发布" in dm.text
