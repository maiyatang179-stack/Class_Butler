"""6A 数据迁移：GroupPlan/GroupChoice/group_key 完整复制到 TeamPlan/Team/TeamMember。

用 MigrationExecutor 回退到旧结构插入样例数据，前进到最新后逐项断言；
历史快照（target_group_at_publish、audience_snapshot 的 group_key 键）保留不动。
E-1～E-3 返工：名册分组兜底方案、created_at 写回、移出名单学生的选组记录。
"""

from datetime import UTC, datetime

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

# 迁移涉及 DDL：SQLite 的 schema editor 不能在事务内使用，
# 须用 transaction=True 让 pytest-django 不把测试包在事务里。
pytestmark = pytest.mark.django_db(transaction=True)

OLD_STATE = [
    ("roster", "0005_teacher_monitor_roles"),
    ("notices", "0008_notice_on_behalf_of_notice_published_by_and_more"),
]

_OLD_CREATED_AT = datetime(2026, 11, 20, 8, 0, tzinfo=UTC)
_OLD_CLOSED_AT = datetime(2026, 11, 10, 8, 0, tzinfo=UTC)


def test_group_data_migrated_to_teams():
    executor = MigrationExecutor(connection)
    executor.migrate(OLD_STATE)
    old_apps = executor.loader.project_state(OLD_STATE).apps

    Classroom = old_apps.get_model("roster", "Classroom")
    Student = old_apps.get_model("roster", "Student")
    Membership = old_apps.get_model("roster", "Membership")
    GroupPlan = old_apps.get_model("roster", "GroupPlan")
    GroupChoice = old_apps.get_model("roster", "GroupChoice")
    Notice = old_apps.get_model("notices", "Notice")
    NoticeRevision = old_apps.get_model("notices", "NoticeRevision")
    Assignment = old_apps.get_model("notices", "Assignment")

    room = Classroom.objects.create(name="迁移班", short_prefix="MG", timezone="Asia/Shanghai", next_seq=0)
    students = {
        no: Student.objects.create(student_no=no, name=name)
        for no, name in (("M001", "甲"), ("M002", "乙"), ("M003", "丙"))
    }
    m1 = Membership.objects.create(classroom=room, student=students["M001"], group_key="一组", active=True)
    m2 = Membership.objects.create(classroom=room, student=students["M002"], group_key="", active=True)
    m3 = Membership.objects.create(classroom=room, student=students["M003"], group_key="二组", active=True)

    active_plan = GroupPlan.objects.create(
        classroom=room, title="现方案", mode="self", names=["一组", "二组"], active=True
    )
    old_plan = GroupPlan.objects.create(
        classroom=room, title="旧方案", mode="fixed", names=["旧一组"], active=False
    )
    GroupChoice.objects.create(plan=active_plan, student=students["M001"], group_name="一组")
    # m3 有 group_key 但没有 GroupChoice，应补一条 TeamMember；m2 group_key 为空不补。

    # E-3：已被移出名单的学生，在旧方案里的选组记录也应保留
    out_student = Student.objects.create(student_no="M007", name="庚")
    m_out = Membership.objects.create(classroom=room, student=out_student, group_key="", active=False)
    GroupChoice.objects.create(plan=active_plan, student=out_student, group_name="二组")

    # E-1：只有 group_key、没有任何方案的班级（组名来自名册导入）
    roster_room = Classroom.objects.create(name="名册班", short_prefix="MC", timezone="Asia/Shanghai", next_seq=0)
    m4 = Membership.objects.create(
        classroom=roster_room,
        student=Student.objects.create(student_no="M004", name="丁"),
        group_key="第二组", active=True,
    )
    m5 = Membership.objects.create(
        classroom=roster_room,
        student=Student.objects.create(student_no="M005", name="戊"),
        group_key="第一组", active=True,
    )
    Membership.objects.create(
        classroom=roster_room,
        student=Student.objects.create(student_no="M006", name="己"),
        group_key="", active=True,
    )

    # E-2：旧方案的 created_at 固定（GroupPlan.created_at 也是 auto_now_add，用 update 写回）
    GroupPlan.objects.filter(pk=active_plan.pk).update(created_at=_OLD_CREATED_AT)
    GroupPlan.objects.filter(pk=old_plan.pk).update(created_at=_OLD_CLOSED_AT)

    notice = Notice.objects.create(
        classroom=room, short_code="MG-001", status="active", template="other",
        current_revision=1, created_by="tester",
    )
    revision = NoticeRevision.objects.create(
        notice=notice, revision=1, title="旧通知", group_plan=old_plan,
        audience_snapshot=[{"student_id": str(students["M001"].pk), "student_no": "M001", "group_key": "一组"}],
    )
    assignment = Assignment.objects.create(
        notice=notice, student=students["M001"], classroom=room, target_group_at_publish="一组"
    )

    # 前向前重新构造 executor：旧实例的 loader 缓存了构造时的已应用状态
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())

    from apps.notices.models import Assignment as NewAssignment
    from apps.notices.models import NoticeRevision as NewRevision
    from apps.roster.models import Classroom as NewClassroom
    from apps.roster.models import Team, TeamMember, TeamPlan

    new_room = NewClassroom.objects.get(pk=room.pk)
    assert TeamPlan.objects.count() == 3, "现方案 + 旧方案 + 名册分组兜底方案"
    new_active = TeamPlan.objects.get(classroom=new_room, scope="class", active=True)
    new_old = TeamPlan.objects.get(classroom=new_room, scope="class", active=False)
    assert (new_active.title, new_active.mode) == ("现方案", "self")
    assert (new_old.title, new_old.mode) == ("旧方案", "fixed")
    assert new_active.created_at == _OLD_CREATED_AT, "E-2：active 方案的 created_at 保持不变"
    assert new_old.created_at == _OLD_CLOSED_AT, "E-2：已结束方案的 created_at 保持不变"
    assert [t.name for t in Team.objects.filter(plan=new_active).order_by("sort", "pk")] == ["一组", "二组"]
    assert [t.name for t in Team.objects.filter(plan=new_old).order_by("sort", "pk")] == ["旧一组"]

    assert TeamMember.objects.filter(plan=new_active).count() == 3, "GroupChoice 2 条 + 按 group_key 补 1 条"
    names = {row.membership_id: row.team.name for row in TeamMember.objects.filter(plan=new_active)}
    assert names[m1.pk] == "一组"
    assert names[m3.pk] == "二组", "有 group_key 无 GroupChoice 的成员应补 TeamMember"
    assert names[m_out.pk] == "二组", "E-3：已被移出名单的学生选组记录保留"
    assert m2.pk not in names

    # E-1：名册班的“名册分组”兜底方案，组名去重按名称排序，成员入组
    new_roster_room = NewClassroom.objects.get(pk=roster_room.pk)
    roster_plan = TeamPlan.objects.get(classroom=new_roster_room, scope="class", active=True)
    assert (roster_plan.title, roster_plan.mode) == ("名册分组", "fixed")
    assert [t.name for t in Team.objects.filter(plan=roster_plan).order_by("sort", "pk")] == ["第一组", "第二组"]
    roster_names = {row.membership_id: row.team.name for row in TeamMember.objects.filter(plan=roster_plan)}
    assert roster_names == {m4.pk: "第二组", m5.pk: "第一组"}, "E-1：名册分组的小组和成员都在"

    new_revision = NewRevision.objects.get(pk=revision.pk)
    assert new_revision.team_plan_id == new_old.pk, "NoticeRevision.team_plan 按对应关系复制"
    assert new_revision.audience_snapshot[0]["group_key"] == "一组", "历史快照保留不动"
    new_assignment = NewAssignment.objects.get(pk=assignment.pk)
    assert new_assignment.target_group_at_publish == "一组", "历史快照字段保留不动"

    with connection.cursor() as cursor:
        tables = connection.introspection.table_names()
        assert "roster_groupplan" not in tables
        assert "roster_groupchoice" not in tables
        columns = [c.name for c in connection.introspection.get_table_description(cursor, "roster_membership")]
    assert "group_key" not in columns, "Membership.group_key 已删除"
    # schema editor 退出后会把 SQLite 外键检查留在开启状态，恢复默认关闭，
    # 避免 pytest-django teardown flush 时误报外键违反。
    with connection.cursor() as cursor:
        cursor.execute("PRAGMA foreign_keys = OFF")
