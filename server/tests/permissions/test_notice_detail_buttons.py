"""返工4：通知详情按权限分别显示催办与管理按钮。

学委（can_remind=True, can_manage=False）只看到催办按钮，看不到修订/归档/取消
和人工更正列；老师（两者皆 True）全部可见。
"""

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

pytestmark = pytest.mark.django_db


@pytest.fixture
def notice(two_classes):
    from apps.workflows.publish_notice import PublishItem, publish_notice

    return publish_notice(
        classroom=two_classes.class_a, author=two_classes.user_a,
        item=PublishItem(title="按钮权限测试", audience_type="class", audience_label="",
                         due_at=datetime(2026, 11, 30, 18, tzinfo=ZoneInfo("Asia/Shanghai")),
                         remind_before_minutes=60, evidence="按钮权限测试"))


def _detail_url(two_classes, notice):
    return f"/classes/{two_classes.class_a.id}/notices/{notice.short_code}/"


def test_monitor_sees_remind_but_not_manage_buttons(two_classes, client, notice):
    client.force_login(two_classes.teacher_a)
    body = client.get(_detail_url(two_classes, notice)).content.decode()
    assert "催办" in body, "学委应能看到催办按钮"
    assert "取消" not in body, "学委不应看到取消按钮"
    assert ">修订</button>" not in body and ">归档</button>" not in body, "学委不应看到修订与归档按钮"
    assert "人工更正" not in body, "学委不应看到人工更正列"


def test_teacher_sees_both_buttons(two_classes, client, notice):
    client.force_login(two_classes.user_a)
    body = client.get(_detail_url(two_classes, notice)).content.decode()
    assert "催办" in body, "老师应能看到催办按钮"
    assert "取消" in body and "修订" in body and "归档" in body, "老师应能看到管理按钮"
    assert "人工更正" in body, "老师应能看到人工更正列"


def test_admin_sees_manage_buttons(two_classes, client, django_user_model, notice):
    admin = django_user_model.objects.create_superuser("detail-admin", password="pw")
    client.force_login(admin)
    body = client.get(_detail_url(two_classes, notice)).content.decode()
    assert "催办" in body and "取消" in body and "人工更正" in body
