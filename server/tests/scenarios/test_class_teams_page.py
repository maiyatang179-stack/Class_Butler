"""6A 长期小组页面：老师建方案/调组/结束、学委只读、学生自选、导入报错。"""

from datetime import UTC, datetime

import pytest
from django.urls import reverse

from apps.roster.models import Membership, Student, Team, TeamMember, TeamPlan
from apps.roster.teams import change_teams

pytestmark = pytest.mark.django_db

_NOW = datetime(2026, 11, 24, 9, 0, tzinfo=UTC)


@pytest.fixture
def frozen_now(monkeypatch):
    import django.utils.timezone as djtz

    monkeypatch.setattr(djtz, "now", lambda: _NOW)
    return _NOW


def _student_with_account(two_classes, django_user_model, username, student_no, name):
    user = django_user_model.objects.create_user(username, password="pw")
    student = Student.objects.create(student_no=student_no, name=name, web_user=user)
    membership = Membership.objects.create(classroom=two_classes.class_a, student=student)
    return user, membership


def _create_plan(room, owner, title="实训分组", mode="self", names="第一组\n第二组"):
    change_teams(owner, room.pk, {"action": "create", "title": title, "mode": mode, "names": names})
    return TeamPlan.objects.get(classroom=room, scope="class", active=True)


def test_teacher_creates_plan(two_classes, client):
    """老师新建方案：无方案时显示新建表单，建好后显示方案名、方式与组卡。"""
    room = two_classes.class_a
    url = reverse("class-groups", args=[room.pk])
    client.force_login(two_classes.user_a)
    body = client.get(url).content.decode()
    assert "新建班级小组" in body

    client.post(url, {"action": "create", "title": "实训分组", "mode": "self", "names": "第一组\n第二组"})
    body = client.get(url).content.decode()
    assert "实训分组" in body
    assert "学生自选" in body
    assert "第一组" in body and "第二组" in body
    assert "还没分组" in body


def test_teacher_assigns_members(two_classes, client, django_user_model):
    """老师统一保存调组：页面分组随 assign 更新。"""
    room = two_classes.class_a
    plan = _create_plan(room, two_classes.user_a)
    _, m1 = _student_with_account(two_classes, django_user_model, "t-stu1", "T001", "调组甲")
    _, m2 = _student_with_account(two_classes, django_user_model, "t-stu2", "T002", "调组乙")
    url = reverse("class-groups", args=[room.pk])
    client.force_login(two_classes.user_a)
    client.post(url, {"action": "assign", "plan_id": plan.pk,
                      f"student_{m1.student_id}": "第一组", f"student_{m2.student_id}": "第二组"})
    assert TeamMember.objects.get(plan=plan, membership=m1).team.name == "第一组"
    assert TeamMember.objects.get(plan=plan, membership=m2).team.name == "第二组"
    body = client.get(url).content.decode()
    assert "调组甲" in body and "调组乙" in body


def test_teacher_closes_plan(two_classes, client, frozen_now):
    """结束方案：方案进已结束区、结束按钮带确认弹窗、closed_at 固定。"""
    room = two_classes.class_a
    plan = _create_plan(room, two_classes.user_a)
    url = reverse("class-groups", args=[room.pk])
    client.force_login(two_classes.user_a)
    body = client.get(url).content.decode()
    assert "confirm(" in body, "结束按钮应有弹窗确认"

    client.post(url, {"action": "close", "plan_id": plan.pk})
    plan.refresh_from_db()
    assert plan.active is False
    assert plan.closed_at == frozen_now
    body = client.get(url).content.decode()
    assert "已结束的方案" in body
    assert "新建班级小组" in body, "结束后可再新建"


def test_unassigned_block_lists_students(two_classes, client, django_user_model):
    """还没分组块列出未入组学生；入组后不再列出。"""
    room = two_classes.class_a
    plan = _create_plan(room, two_classes.user_a)
    _, m1 = _student_with_account(two_classes, django_user_model, "t-stu3", "T003", "未组甲")
    url = reverse("class-groups", args=[room.pk])
    client.force_login(two_classes.user_a)
    body = client.get(url).content.decode()
    assert "还没分组" in body and "未组甲" in body

    client.post(url, {"action": "assign", "plan_id": plan.pk, f"student_{m1.student_id}": "第一组"})
    body = client.get(url).content.decode()
    assert "未组甲" in body, "组员名单里应显示"


def test_monitor_readonly_post_rejected(two_classes, client):
    """学委只读：GET 无表单按钮，POST 管理动作一律 404。"""
    room = two_classes.class_a
    url = reverse("class-groups", args=[room.pk])
    client.force_login(two_classes.teacher_a)
    body = client.get(url).content.decode()
    assert "新建班级小组" not in body
    assert "结束这个方案" not in body
    assert "保存成员分配" not in body

    assert client.post(url, {"action": "create", "title": "x", "mode": "self", "names": "一组"}).status_code == 404
    assert client.post(url, {"action": "close", "plan_id": "1"}).status_code == 404
    assert client.post(url, {"action": "assign", "plan_id": "1"}).status_code == 404


def test_student_views_and_joins(two_classes, client, django_user_model):
    """学生看到我的小组与自选下拉，POST join 生效。"""
    room = two_classes.class_a
    plan = _create_plan(room, two_classes.user_a)
    user, membership = _student_with_account(two_classes, django_user_model, "t-stu4", "T004", "自选甲")
    url = reverse("class-groups", args=[room.pk])
    client.force_login(user)
    body = client.get(url).content.decode()
    assert "我的小组" in body
    assert "请选择你的小组" in body, "自选模式未分组应显示选组指引"
    assert "加入" in body, "自选模式应有加入按钮"

    client.post(url, {"action": "join", "plan_id": plan.pk, "group_name": "第二组"})
    assert TeamMember.objects.get(plan=plan, membership=membership).team.name == "第二组"
    body = client.get(url).content.decode()
    assert "第二组" in body and "我的小组" in body, "加入后我的小组卡应显示组名"


def test_student_fixed_cannot_join(two_classes, client, django_user_model):
    """老师指定模式：学生无下拉，POST join 被拒。"""
    room = two_classes.class_a
    plan = _create_plan(room, two_classes.user_a, mode="fixed")
    user, membership = _student_with_account(two_classes, django_user_model, "t-stu5", "T005", "指定甲")
    url = reverse("class-groups", args=[room.pk])
    client.force_login(user)
    body = client.get(url).content.decode()
    assert "加入" not in body, "指定模式不应有加入按钮"

    resp = client.post(url, {"action": "join", "plan_id": plan.pk, "group_name": "第一组"})
    assert resp.status_code == 200
    assert "不能自选" in resp.content.decode()
    assert not TeamMember.objects.filter(plan=plan, membership=membership).exists()


def test_parse_roster_csv_header_aliases(two_classes):
    """新表头 group 与旧表头 group_key 都通过；其他表头报错。"""
    from apps.roster.csv_import import RosterFormatError, parse_roster_csv

    for header in ("group", "group_key"):
        preview = parse_roster_csv(f"student_no,name,{header}\nS100,某同学,第一组\n")
        assert preview["rows"][0]["group"] == "第一组"
    with pytest.raises(RosterFormatError):
        parse_roster_csv("student_no,name,班级\nS100,某同学,第一组\n")


def test_roster_import_requires_plan_for_group(two_classes, client):
    """无方案却填组：整体报错"请先在长期小组里新建方案"。"""
    from django.core.files.uploadedfile import SimpleUploadedFile

    room = two_classes.class_a
    url = reverse("console-roster-import", args=[room.pk])
    client.force_login(two_classes.user_a)
    csv_bytes = "student_no,name,group\nS200,导入甲,第一组\n".encode()
    resp = client.post(url, {"csv_file": SimpleUploadedFile("r.csv", csv_bytes), "confirm": ""})
    assert "请先在长期小组里新建方案" in resp.content.decode()


def test_roster_import_unknown_team_and_commit(two_classes, client, django_user_model):
    """组名不存在逐行报错；正常导入后 TeamMember 落位、组列为空保持原分组。"""
    from django.core.files.uploadedfile import SimpleUploadedFile

    from apps.roster.csv_import import commit_roster, parse_roster_csv

    room = two_classes.class_a
    plan = _create_plan(room, two_classes.user_a)
    url = reverse("console-roster-import", args=[room.pk])
    client.force_login(two_classes.user_a)

    bad = "student_no,name,group\nS201,导入乙,不存在的组\n".encode()
    body = client.post(url, {"csv_file": SimpleUploadedFile("b.csv", bad), "confirm": ""}).content.decode()
    assert "未知小组「不存在的组」" in body

    preview = parse_roster_csv("student_no,name,group\nS202,导入丙,第一组\n")
    commit_roster(room, preview["rows"])
    membership = Membership.objects.get(classroom=room, student__student_no="S202")
    assert TeamMember.objects.get(plan=plan, membership=membership).team.name == "第一组"

    # E-6：组列为空重新导入（如老师只补导新同学），仍在原来的组里
    preview = parse_roster_csv("student_no,name,group\nS202,导入丙,\n")
    commit_roster(room, preview["rows"])
    assert TeamMember.objects.get(plan=plan, membership=membership).team.name == "第一组", (
        "组列为空应保持原来的分组不变"
    )


def test_my_classes_and_roster_show_team(two_classes, client, django_user_model):
    """我的班级与名册页显示当前方案组名；无方案时显示暂未分组。"""
    room = two_classes.class_a
    user, membership = _student_with_account(two_classes, django_user_model, "t-stu6", "T006", "联动甲")
    my_classes_url = reverse("my-classes")
    client.force_login(user)
    body = client.get(my_classes_url).content.decode()
    assert "暂未分组" in body

    plan = _create_plan(room, two_classes.user_a)
    TeamMember.objects.create(
        plan=plan, team=Team.objects.get(plan=plan, name="第一组"), membership=membership
    )
    body = client.get(my_classes_url).content.decode()
    assert "第一组" in body

    client.force_login(two_classes.user_a)
    body = client.get(reverse("console-roster", args=[room.pk])).content.decode()
    assert "第一组" in body
