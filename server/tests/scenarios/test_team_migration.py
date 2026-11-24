"""6A 数据迁移：GroupPlan/GroupChoice/group_key 完整复制到 TeamPlan/Team/TeamMember。

用 MigrationExecutor 回退到旧结构插入样例数据，前进到最新后逐项断言；
历史快照（target_group_at_publish、audience_snapshot 的 group_key 键）保留不动。
"""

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
    assert TeamPlan.objects.count() == 2
    new_active = TeamPlan.objects.get(classroom=new_room, scope="class", active=True)
    new_old = TeamPlan.objects.get(classroom=new_room, scope="class", active=False)
    assert (new_active.title, new_active.mode) == ("现方案", "self")
    assert (new_old.title, new_old.mode) == ("旧方案", "fixed")
    assert [t.name for t in Team.objects.filter(plan=new_active).order_by("sort", "pk")] == ["一组", "二组"]
    assert [t.name for t in Team.objects.filter(plan=new_old).order_by("sort", "pk")] == ["旧一组"]

    assert TeamMember.objects.filter(plan=new_active).count() == 2, "GroupChoice 1 条 + 按 group_key 补 1 条"
    names = {row.membership_id: row.team.name for row in TeamMember.objects.filter(plan=new_active)}
    assert names[m1.pk] == "一组"
    assert names[m3.pk] == "二组", "有 group_key 无 GroupChoice 的成员应补 TeamMember"
    assert m2.pk not in names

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
    assert "group_key" not in columns, "Membership.group_key 已删除"    # schema editor 退出后会把 SQLite 外键检查留在开启状态，恢复默认关闭，
    # 避免 pytest-django teardown flush 时误报外键违反。
    with connection.cursor() as cursor:
        cursor.execute("PRAGMA foreign_keys = OFF")
