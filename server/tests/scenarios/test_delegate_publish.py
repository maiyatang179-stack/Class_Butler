"""5B 学委代发：代发对象选择、发布身份显示、老师待办提醒。"""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest
from django.urls import reverse

from apps.chat.models import DirectMessage
from apps.notices.models import Notice
from apps.roster.models import ClassRole, Membership, Student
from apps.workflows.assistant_flow import (
    FlowError,
    choose_template,
    confirm,
    handle_text,
    start_or_resume,
)
from apps.workflows.direct_messages import publish_by_text

pytestmark = pytest.mark.django_db

_NOW = datetime(2026, 11, 24, 9, 0, tzinfo=UTC)


@pytest.fixture
def frozen_now(monkeypatch):
    import django.utils.timezone as djtz

    monkeypatch.setattr(djtz, "now", lambda: _NOW)
    return _NOW


@pytest.fixture
def second_teacher(two_classes, django_user_model):
    teacher = django_user_model.objects.create_user("teacher_second", password="pw")
    teacher.first_name = "王"
    teacher.save()
    ClassRole.objects.create(classroom=two_classes.class_a, web_user=teacher, role=ClassRole.ROLE_TEACHER)
    return teacher


def _last_text(draft):
    return draft.turns.filter(role="assistant").last().text


def test_monitor_single_teacher_auto_selected(two_classes, frozen_now, student_user):
    """单老师班级：学委发布自动选中代发老师，卡片显示发布身份。"""
    draft = start_or_resume(two_classes.teacher_a)
    assert draft.classroom == two_classes.class_a
    draft = choose_template(draft, "homework", frozen_now)
    assert draft.slots.get("on_behalf_of") == str(two_classes.user_a.pk), "单老师应自动选中"
    assert draft.asking == "title", "代发老师确定后正常追问必填项"

    draft = handle_text(draft, "交作业", frozen_now)
    draft = handle_text(draft, "明天18点", frozen_now)
    assert draft.status == "confirming"
    card = _last_text(draft)
    assert "发布身份：teacher_a代owner_a" in card

    result = confirm(draft, two_classes.teacher_a, now=frozen_now)
    assert result is not None
    notice = result.notice
    assert notice.published_by == two_classes.teacher_a
    assert notice.on_behalf_of == two_classes.user_a


def test_monitor_multi_teachers_asked_first(two_classes, frozen_now, second_teacher):
    """多老师班级：第一个必填项问完之前先追问代哪位老师。"""
    draft = start_or_resume(two_classes.teacher_a)
    draft = choose_template(draft, "homework", frozen_now)
    assert draft.asking == "on_behalf_of", "应先追问代哪位老师"
    asking_turn = draft.turns.filter(role="assistant", kind="ask").last()
    assert asking_turn.text == "代哪位老师发布？"
    assert set(asking_turn.choices) == {"owner_a", "王"}

    draft = handle_text(draft, "王", frozen_now)
    assert draft.slots["on_behalf_of"] == str(second_teacher.pk)
    assert draft.asking == "title", "选完老师继续正常追问"

    draft = handle_text(draft, "交作业", frozen_now)
    draft = handle_text(draft, "明天18点", frozen_now)
    result = confirm(draft, two_classes.teacher_a, now=frozen_now)
    assert result.notice.on_behalf_of == second_teacher


def test_monitor_wrong_teacher_name_reasked(two_classes, frozen_now, second_teacher):
    """回答非本班老师姓名：拒绝并重新追问。"""
    draft = start_or_resume(two_classes.teacher_a)
    draft = choose_template(draft, "homework", frozen_now)
    assert draft.asking == "on_behalf_of"
    draft = handle_text(draft, "张老师", frozen_now)
    assert draft.asking == "on_behalf_of", "没找到老师应继续追问"
    assert "没有找到这位老师" in _last_text(draft)
    assert not draft.slots.get("on_behalf_of")


def test_confirm_rejects_forged_teacher(two_classes, frozen_now, second_teacher):
    """伪造非本班老师的 pk：confirm 抛 FlowError，不发布。"""
    draft = start_or_resume(two_classes.teacher_a)
    draft = choose_template(draft, "homework", frozen_now)
    draft.slots["on_behalf_of"] = str(two_classes.user_b.pk)  # user_b 是 B 班老师
    draft.slots["title"] = "交作业"
    draft.slots["due_at"] = datetime(2026, 11, 28, 10, 0, tzinfo=ZoneInfo("UTC")).isoformat()
    draft.status = "confirming"
    draft.save(update_fields=["slots", "status"])
    with pytest.raises(FlowError) as exc:
        confirm(draft, two_classes.teacher_a, now=frozen_now)
    assert exc.value.code == "INVALID_ON_BEHALF"
    assert Notice.objects.count() == 0


def test_class_without_teacher_blocks_monitor(two_classes, frozen_now, django_user_model):
    """本班没有老师：学委不能发布。"""
    from apps.roster import services as roster_services

    empty = roster_services.create_classroom("空班", "EM")
    monitor = django_user_model.objects.create_user("monitor_empty", password="pw")
    ClassRole.objects.create(classroom=empty, web_user=monitor, role=ClassRole.ROLE_MONITOR)
    draft = start_or_resume(monitor)
    draft.classroom = empty
    draft.save(update_fields=["classroom"])
    draft = choose_template(draft, "homework", frozen_now)
    assert draft.asking == "", "无老师班不应开始追问"
    assert "本班还没有老师，请联系管理员" in _last_text(draft)
    assert Notice.objects.count() == 0


def test_teacher_publish_has_no_identity_line(two_classes, frozen_now):
    """老师本人发布：卡片不显示发布身份。"""
    draft = start_or_resume(two_classes.user_a)
    draft = choose_template(draft, "homework", frozen_now)
    assert draft.slots.get("on_behalf_of") is None, "老师发布不需要代发对象"
    draft = handle_text(draft, "交作业", frozen_now)
    draft = handle_text(draft, "明天18点", frozen_now)
    assert "发布身份" not in _last_text(draft)


def test_dm_and_group_card_show_publisher(two_classes, frozen_now, student_user):
    """私聊与群聊卡片显示发布身份文案。"""
    draft = start_or_resume(two_classes.teacher_a)
    draft = choose_template(draft, "homework", frozen_now)
    draft = handle_text(draft, "交作业", frozen_now)
    draft = handle_text(draft, "明天18点", frozen_now)
    result = confirm(draft, two_classes.teacher_a, now=frozen_now)

    dm = DirectMessage.objects.get(recipient=student_user, notice=result.notice, kind="new")
    assert "teacher_a代owner_a发布" in dm.text

    assert publish_by_text(result.notice) == "teacher_a代owner_a发布"

    from django.test import Client

    client = Client()
    client.force_login(student_user)
    body = client.get(reverse("class-chat", args=[two_classes.class_a.pk])).content.decode()
    assert "teacher_a代owner_a发布" in body, "群聊卡片应显示发布身份"


def test_teacher_ack_card_lifecycle(two_classes, frozen_now, client, student_user):
    """老师待办出现代发卡片；点“知道了”后消失；其他老师看不到。"""
    draft = start_or_resume(two_classes.teacher_a)
    draft = choose_template(draft, "homework", frozen_now)
    draft = handle_text(draft, "交作业", frozen_now)
    draft = handle_text(draft, "明天18点", frozen_now)
    result = confirm(draft, two_classes.teacher_a, now=frozen_now)

    client.force_login(two_classes.user_a)
    body = client.get(reverse("my-tasks")).content.decode()
    assert "teacher_a代您发布了" in body
    assert result.notice.short_code in body
    assert "交作业" in body
    assert "知道了" in body

    client.force_login(two_classes.user_b)
    other = client.get(reverse("my-tasks")).content.decode()
    assert "teacher_a代您发布了" not in other, "其他老师看不到"

    client.force_login(two_classes.user_a)
    resp = client.post(reverse("teacher-ack", args=[result.notice.pk]))
    assert resp.status_code == 302
    result.notice.refresh_from_db()
    assert result.notice.teacher_seen_at is not None
    body = client.get(reverse("my-tasks")).content.decode()
    assert "teacher_a代您发布了" not in body, "点了知道了以后卡片消失"

    client.force_login(two_classes.user_b)
    assert client.post(reverse("teacher-ack", args=[result.notice.pk])).status_code == 404, "其他老师不能点"


@pytest.fixture
def student_user(two_classes, django_user_model):
    user = django_user_model.objects.create_user("stu_delegate", password="pw")
    student = Student.objects.create(student_no="S500", name="代发学生", web_user=user)
    Membership.objects.create(classroom=two_classes.class_a, student=student)
    return user
