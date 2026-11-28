"""任务五：待办页改版。

学生卡片固定四行（班级·编号/事项/截止+状态/动作按钮，完成后按钮变状态标签）；
设备提醒合并为单开关；fragment 局部刷新返回列表片段；老师学委待办列出
管理班里已过截止仍有人未完成的通知；学生+管理身份双区块。
"""

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from apps.roster.models import Membership, Student

pytestmark = pytest.mark.django_db


def _publish(two_classes, author, title, due_at):
    from apps.workflows.publish_notice import PublishItem, publish_notice

    return publish_notice(classroom=two_classes.class_a, author=author,
                          item=PublishItem(title=title, audience_type="class", audience_label="",
                                           due_at=due_at, remind_before_minutes=60, evidence=title))


@pytest.fixture
def overdue_notice(two_classes):
    """已过截止且有人未完成的通知（老师待办应命中）。"""
    due = datetime(2026, 11, 20, 18, tzinfo=ZoneInfo("Asia/Shanghai"))
    return _publish(two_classes, two_classes.user_a, "逾期未交报告", due)


def _student(django_user_model, two_classes, username):
    user = django_user_model.objects.create_user(username, password="pw")
    student = Student.objects.create(student_no=f"T{username[-4:]}", name=username, web_user=user)
    Membership.objects.create(classroom=two_classes.class_a, student=student)
    return user


def test_student_card_buttons_become_labels(two_classes, client, django_user_model):
    user = _student(django_user_model, two_classes, "task-student")
    notice = _publish(two_classes, two_classes.user_a, "提交报告",
                      datetime(2026, 11, 30, 18, tzinfo=ZoneInfo("Asia/Shanghai")))
    assignment = notice.assignment_set.get(student__web_user=user)
    client.force_login(user)
    body = client.get("/tasks/").content.decode()
    assert "确认收到" in body and "我已完成" in body, "未完成时按钮写动作"
    assert "已确认" not in body

    client.post(f"/tasks/{assignment.pk}/receipt/", {"action": "ack"})
    body = client.get("/tasks/").content.decode()
    assert "已确认" in body, "确认后按钮变成状态标签"
    assert "确认收到" not in body, "已确认后不能再点确认"
    assert "我已完成" in body

    client.post(f"/tasks/{assignment.pk}/receipt/", {"action": "done"})
    body = client.get("/tasks/?view=done").content.decode()
    assert "已完成" in body
    assert "我已完成" not in body, "完成后按钮变成状态标签，不能再点"


def test_fragment_returns_list_only(two_classes, client):
    client.force_login(two_classes.user_a)
    resp = client.get("/tasks/?fragment=1")
    body = resp.content.decode()
    assert "task-pane" not in body, "片段不含整页框架"
    assert "devicePush" not in body, "片段不含整页脚本"


def test_push_toggle_is_single_button(two_classes, client, settings, django_user_model):
    settings.WEB_PUSH_PUBLIC_KEY = "test-key"
    user = _student(django_user_model, two_classes, "push-student")
    client.force_login(user)
    body = client.get("/tasks/").content.decode()
    assert "设备提醒：未开启" in body
    assert 'id="enable"' not in body and 'id="disable"' not in body, "旧双按钮不得残留"


def test_no_full_page_reload_script(two_classes, client):
    client.force_login(two_classes.user_a)
    body = client.get("/tasks/").content.decode()
    assert "location.reload()" not in body, "去掉整页刷新"


def test_teacher_todo_lists_overdue(two_classes, client, overdue_notice):
    client.force_login(two_classes.user_a)
    body = client.get("/tasks/").content.decode()
    assert "需要我处理" in body
    assert "逾期未交报告" in body
    assert "人未完成" in body
    assert f"/classes/{two_classes.class_a.id}/notices/{overdue_notice.short_code}/" in body


def test_monitor_todo_lists_overdue(two_classes, client, overdue_notice):
    client.force_login(two_classes.teacher_a)
    body = client.get("/tasks/").content.decode()
    assert "逾期未交报告" in body


def test_student_todo_shows_empty_state_for_manage(two_classes, client, django_user_model):
    user = _student(django_user_model, two_classes, "only-student")
    client.force_login(user)
    body = client.get("/tasks/").content.decode()
    assert "需要我处理" not in body, "纯学生不显示管理区块"


def test_tasks_page_has_view_tabs(two_classes, client, django_user_model):
    user = _student(django_user_model, two_classes, "tabs-student")
    client.force_login(user)
    body = client.get("/tasks/").content.decode()
    assert 'href="/tasks/?view=pending"' in body, "须有待处理标签链接"
    assert 'href="/tasks/?view=done"' in body, "须有已完成标签链接"


def test_done_view_returns_only_completed(two_classes, client, django_user_model):
    user = _student(django_user_model, two_classes, "tab-student")
    notice = _publish(two_classes, two_classes.user_a, "标签页测试",
                      datetime(2026, 11, 30, 18, tzinfo=ZoneInfo("Asia/Shanghai")))
    assignment = notice.assignment_set.get(student__web_user=user)
    client.force_login(user)
    pending_body = client.get("/tasks/?view=pending").content.decode()
    assert "标签页测试" in pending_body
    client.post(f"/tasks/{assignment.pk}/receipt/", {"action": "done"})
    done_body = client.get("/tasks/?view=done").content.decode()
    assert "标签页测试" in done_body
    pending_body = client.get("/tasks/?view=pending").content.decode()
    assert "标签页测试" not in pending_body, "完成后待处理视图不再显示"


def test_manager_without_membership_sees_only_manage_section(two_classes, client):
    """只管班、没有班籍的老师：无“我的任务”与“设备提醒”，有“暂时没有需要处理的事”。"""
    client.force_login(two_classes.user_a)
    body = client.get("/tasks/").content.decode()
    assert "我的任务" not in body, "无班籍不显示我的任务区块"
    assert "设备提醒" not in body, "无班籍不显示设备提醒开关"
    assert "暂时没有需要处理的事" in body, "管理区块空状态始终显示"
    assert "需要我处理" in body
    assert "目前没有待处理的事项" not in body, "无班籍不显示任务列表空卡片"
    assert 'id="task-list"' not in body, "无班籍不渲染任务列表容器"


def test_fragment_carries_data_version(two_classes, client, django_user_model):
    user = _student(django_user_model, two_classes, "ver-student")
    _publish(two_classes, two_classes.user_a, "版本号测试",
             datetime(2026, 11, 30, 18, tzinfo=ZoneInfo("Asia/Shanghai")))
    client.force_login(user)
    body1 = client.get("/tasks/?fragment=1").content.decode()
    assert 'data-version="' in body1, "片段须携带 data-version"

    assignment = None
    from apps.notices.models import Assignment

    assignment = Assignment.objects.get(student__web_user=user)
    client.post(f"/tasks/{assignment.pk}/receipt/", {"action": "done"})
    body2 = client.get("/tasks/?view=done&fragment=1").content.decode()
    assert 'data-version="' in body2
    version1 = body1.split('data-version="')[1].split('"')[0]
    version2 = body2.split('data-version="')[1].split('"')[0]
    assert version1 != version2, "回执变化后版本号必须变化"


def test_version_changes_when_notice_cancelled(two_classes, client, django_user_model):
    """取消较早的一条通知：任务条数减少，即使剩余任务时间戳不变，版本号也必须变化。"""
    from datetime import UTC, datetime

    user = _student(django_user_model, two_classes, "cancel-student")
    early = _publish(two_classes, two_classes.user_a, "较早通知",
                     datetime(2026, 11, 25, 18, tzinfo=ZoneInfo("Asia/Shanghai")))
    _publish(two_classes, two_classes.user_a, "较晚通知",
             datetime(2026, 11, 28, 18, tzinfo=ZoneInfo("Asia/Shanghai")))
    client.force_login(user)
    body1 = client.get("/tasks/?fragment=1").content.decode()
    version1 = body1.split('data-version="')[1].split('"')[0]
    assert version1.startswith("2|"), f"两条任务时版本号应以条数开头，实际 {version1}"

    early.status = "cancelled"
    early.save(update_fields=["status"])
    from apps.notices.models import Assignment

    Assignment.objects.filter(notice=early).update(revoked_at=datetime(2026, 11, 23, 9, tzinfo=UTC))
    body2 = client.get("/tasks/?fragment=1").content.decode()
    version2 = body2.split('data-version="')[1].split('"')[0]
    assert version2.startswith("1|"), f"取消后应剩一条任务，实际 {version2}"
    assert version2 != version1, "取消通知后版本号必须变化"


def test_dual_identity_sees_both_sections(two_classes, client, django_user_model, overdue_notice):
    """B 班学生 + A 班老师：上下两个区块都显示。"""
    user = django_user_model.objects.create_user("dual-user", password="pw")
    student = Student.objects.create(student_no="D0001", name="双身份", web_user=user)
    Membership.objects.create(classroom=two_classes.class_b, student=student)
    from apps.roster.models import ClassRole

    ClassRole.objects.create(classroom=two_classes.class_a, web_user=user, role=ClassRole.ROLE_TEACHER)
    notice_b = _publish_b(two_classes, user)
    client.force_login(user)
    body = client.get("/tasks/").content.decode()
    assert "我的任务" in body and "需要我处理" in body
    assert notice_b in body and "逾期未交报告" in body


def _publish_b(two_classes, user):
    from apps.workflows.publish_notice import PublishItem, publish_notice

    n = publish_notice(classroom=two_classes.class_b, author=two_classes.user_b,
                       item=PublishItem(title="B班作业", audience_type="class", audience_label="",
                                        due_at=datetime(2026, 11, 30, 18, tzinfo=ZoneInfo("Asia/Shanghai")),
                                        remind_before_minutes=60, evidence="B班作业"))
    return n.short_code

def _make_ten_tasks(two_classes, django_user_model):
    """1 名学生 × 10 条待办：混入长期小组通知与临时组队通知。"""
    from datetime import timedelta

    from django.utils import timezone

    from apps.roster.models import Team, TeamMember, TeamPlan
    from apps.roster.teams import create_temp_plan
    from apps.workflows.publish_notice import PublishItem, publish_notice

    user = django_user_model.objects.create_user("query-student", password="pw")
    student = Student.objects.create(student_no="Q0001", name="查询学生", web_user=user)
    Membership.objects.create(classroom=two_classes.class_a, student=student)
    Membership.objects.create(classroom=two_classes.class_b, student=student)

    plan = TeamPlan.objects.create(
        classroom=two_classes.class_a, title="查询测试长期小组", mode=TeamPlan.MODE_FIXED
    )
    team = Team.objects.create(plan=plan, name="第一组", sort=0)
    membership = Membership.objects.get(classroom=two_classes.class_a, student=student)
    TeamMember.objects.create(plan=plan, membership=membership, team=team)
    now = timezone.now()
    titles = [
        ("普通通知一", "class", ""),
        ("普通通知二", "class", ""),
        ("普通通知三", "class", ""),
        ("普通通知四", "class", ""),
        ("普通通知五", "class", ""),
        ("普通通知六", "class", ""),
        ("普通通知七", "class", ""),
        ("普通通知八", "class", ""),
        ("小组通知", "group", "第一组"),
    ]
    for title, audience_type, label in titles:
        publish_notice(
            classroom=two_classes.class_a,
            author=two_classes.user_a,
            item=PublishItem(
                title=title,
                audience_type=audience_type,
                audience_label=label,
                due_at=now + timedelta(days=3),
                remind_before_minutes=60,
                evidence=title,
            ),
        )
    temp_plan = create_temp_plan(
        two_classes.class_b, "查询测试组队", team_size=2,
        mode=TeamPlan.MODE_SELF, join_deadline=now + timedelta(days=2),
    )
    publish_notice(
        classroom=two_classes.class_b,
        author=two_classes.user_b,
        item=PublishItem(
            title="临时组队通知",
            audience_type="class",
            audience_label="",
            due_at=now + timedelta(days=3),
            remind_before_minutes=60,
            evidence="临时组队通知",
        ),
        notice_team_plan=temp_plan,
    )
    return user


def test_tasks_fragment_query_count_under_limit(two_classes, client, django_user_model):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    user = _make_ten_tasks(two_classes, django_user_model)
    client.force_login(user)
    with CaptureQueriesContext(connection) as ctx:
        resp = client.get("/tasks/?fragment=1")
    assert resp.status_code == 200
    assert len(ctx.captured_queries) <= 10, (
        f"10 条待办时 fragment 渲染查询次数应不超过 10，实际 {len(ctx.captured_queries)}"
    )
    body = resp.content.decode()
    assert "我的小组" in body, "批量取组队信息后渲染内容不回归"
    assert "去选小组" in body, "未分组的临时组队行应显示选组入口"


def test_tasks_full_page_query_count_under_limit(two_classes, client, django_user_model):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    user = _make_ten_tasks(two_classes, django_user_model)
    client.force_login(user)
    with CaptureQueriesContext(connection) as ctx:
        resp = client.get("/tasks/")
    assert resp.status_code == 200
    assert len(ctx.captured_queries) <= 20, (
        f"10 条待办时整页渲染查询次数应不超过 20，实际 {len(ctx.captured_queries)}"
    )
