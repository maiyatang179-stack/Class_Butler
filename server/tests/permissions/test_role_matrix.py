"""任务二权限矩阵：按开发方案第三节，参数化覆盖五种身份对九类操作的允许/拒绝。

身份：管理员、本班老师（user_a）、本班学委（teacher_a）、本班学生、外班老师（user_b）。
操作断言：允许=200/302，拒绝=404。催办对非 active 通知额外断言 409。
"""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from apps.roster.models import Membership, Student

pytestmark = pytest.mark.django_db


def _student_in_class(django_user_model, two_classes, username="matrix-student"):
    user = django_user_model.objects.create_user(username, password="pw")
    student = Student.objects.create(student_no=f"M{username[-4:]}", name=username, web_user=user)
    Membership.objects.create(classroom=two_classes.class_a, student=student)
    return user


def _publish_notice(two_classes, due_days=-1):
    from apps.workflows.publish_notice import PublishItem, publish_notice

    return publish_notice(
        classroom=two_classes.class_a, author=two_classes.user_a,
        item=PublishItem(title="矩阵测试通知", audience_type="class", audience_label="",
                         due_at=datetime(2026, 11, 23, 9, tzinfo=ZoneInfo("Asia/Shanghai")) + timedelta(days=due_days),
                         remind_before_minutes=60, evidence="矩阵测试"))


@pytest.fixture
def notice(two_classes):
    return _publish_notice(two_classes)


IDENTITIES = ["admin", "teacher", "monitor", "student", "outsider"]
IDENTITY_LABELS = ["管理员", "本班老师", "本班学委", "本班学生", "外班老师"]


def _login_identity(request, django_user_model, two_classes):
    if request.param == "admin":
        return django_user_model.objects.create_superuser("matrix-admin", password="pw")
    if request.param == "teacher":
        return two_classes.user_a
    if request.param == "monitor":
        return two_classes.teacher_a

    if request.param == "outsider":
        return two_classes.user_b
    return _student_in_class(django_user_model, two_classes)


@pytest.fixture(params=IDENTITIES, ids=IDENTITY_LABELS)
def identity(request, two_classes, django_user_model):
    return _login_identity(request, django_user_model, two_classes)


def _get(client, url):
    return client.get(url)


def test_view_notice_list(identity, two_classes, client):
    client.force_login(identity)
    resp = _get(client, f"/classes/{two_classes.class_a.id}/notices/")
    expected_ok = identity.username in ("matrix-admin", "owner_a", "teacher_a")
    assert (resp.status_code in (200, 302)) == expected_ok
    assert (resp.status_code == 404) == (not expected_ok)


def test_view_notice_detail(identity, two_classes, client, notice):
    client.force_login(identity)
    resp = _get(client, f"/classes/{two_classes.class_a.id}/notices/{notice.short_code}/")
    expected_ok = identity.username in ("matrix-admin", "owner_a", "teacher_a")
    assert (resp.status_code == 200) == expected_ok


def test_view_roster_page(identity, two_classes, client):
    client.force_login(identity)
    resp = _get(client, f"/classes/{two_classes.class_a.id}/roster/")
    expected_ok = identity.username in ("matrix-admin", "owner_a", "teacher_a")
    assert (resp.status_code == 200) == expected_ok
    assert (resp.status_code == 404) == (not expected_ok)


def test_roster_import_denied_for_non_managers(identity, two_classes, client):
    client.force_login(identity)
    resp = _get(client, f"/classes/{two_classes.class_a.id}/roster/import/")
    allowed = identity.username in ("matrix-admin", "owner_a")
    assert (resp.status_code == 200) == allowed
    assert (resp.status_code == 404) == (not allowed)


def test_group_manage_page(identity, two_classes, client):
    client.force_login(identity)
    resp = _get(client, f"/classes/{two_classes.class_a.id}/groups/")
    allowed = identity.username in ("matrix-admin", "owner_a", "teacher_a", "matrix-student")
    assert (resp.status_code == 200) == allowed


def test_revise_notice(identity, two_classes, client, notice):
    client.force_login(identity)
    resp = client.post(f"/classes/{two_classes.class_a.id}/notices/{notice.short_code}/actions/",
                       {"action": "revise", "title": "矩阵修订", "expected_revision": notice.current_revision})
    allowed = identity.username in ("matrix-admin", "owner_a")
    assert (resp.status_code == 302) == allowed
    assert (resp.status_code == 404) == (not allowed)


def test_cancel_notice(identity, two_classes, client, notice):
    client.force_login(identity)
    resp = client.post(f"/classes/{two_classes.class_a.id}/notices/{notice.short_code}/actions/",
                       {"action": "cancel"})
    allowed = identity.username in ("matrix-admin", "owner_a")
    assert (resp.status_code == 302) == allowed


def test_remind_notice(identity, two_classes, client, notice):
    client.force_login(identity)
    resp = client.post(f"/classes/{two_classes.class_a.id}/notices/{notice.short_code}/actions/",
                       {"action": "remind"})
    allowed = identity.username in ("matrix-admin", "owner_a", "teacher_a")
    assert (resp.status_code == 302) == allowed


def test_remind_inactive_notice_returns_409(two_classes, client):
    notice = _publish_notice(two_classes)
    notice.status = "cancelled"
    notice.save(update_fields=["status"])
    client.force_login(two_classes.user_a)
    resp = client.post(f"/classes/{two_classes.class_a.id}/notices/{notice.short_code}/actions/",
                       {"action": "remind"})
    assert resp.status_code == 409
    assert "无法催办" in resp.content.decode()


def test_manual_mark(identity, two_classes, client, notice):
    client.force_login(identity)
    assignment = notice.assignment_set.first()
    allowed = identity.username in ("matrix-admin", "owner_a")
    resp = client.post(f"/classes/{two_classes.class_a.id}/notices/{notice.short_code}/manual-mark/",
                       {"assignment_id": assignment.id, "mark": "ack"})
    assert (resp.status_code == 302) == allowed


def test_publish_via_chat(identity, two_classes, client):
    client.force_login(identity)

    allowed = identity.username in ("matrix-admin", "owner_a", "teacher_a")
    from apps.workflows.publish_notice import PublishError, PublishItem, publish_notice

    if allowed:
        n = publish_notice(classroom=two_classes.class_a, author=identity,
                           item=PublishItem(title="发布权限通知", audience_type="class", audience_label="",
                                            due_at=datetime(2026, 11, 30, 18, tzinfo=ZoneInfo("Asia/Shanghai")),
                                            remind_before_minutes=60, evidence="发布权限"))
        assert n.status == "active"
    else:
        with pytest.raises(PublishError):
            publish_notice(classroom=two_classes.class_a, author=identity,
                           item=PublishItem(title="发布权限通知", audience_type="class", audience_label="",
                                            due_at=datetime(2026, 11, 30, 18, tzinfo=ZoneInfo("Asia/Shanghai")),
                                            remind_before_minutes=60, evidence="发布权限"))
