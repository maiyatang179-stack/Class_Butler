"""init_dev_data.py 演示数据脚本测试：幂等、数据形状、账号文件与密码保密。"""

import sys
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
            classroom__short_prefix="WL", noticerevision__title="周五操场集合"
        ).get()
        assert gathering.template == "gathering"
        assert Assignment.objects.filter(
            notice=gathering, student__student_no="S001", ack_at__isnull=False
        ).exists()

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
