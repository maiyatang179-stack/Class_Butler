"""5B 学委代发：代发对象选择、发布身份显示、老师待办提醒。"""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest
from django.urls import reverse

from apps.chat.models import AssistantDraft, DirectMessage
from apps.notices.models import Notice
from apps.roster.models import ClassRole, Membership, Student
from apps.workflows.assistant_flow import (
    FlowError,
    choose_template,
    confirm,
    discard,
    edit_field,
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


def test_same_name_teachers_labeled_by_username(two_classes, frozen_now, second_teacher, django_user_model):
    """D-4：同名老师选项显示“姓名（用户名）”，按文字找回；裸名歧义退回重问。"""
    third = django_user_model.objects.create_user("teacher_third", password="pw")
    third.first_name = "王"
    third.save()
    ClassRole.objects.create(classroom=two_classes.class_a, web_user=third, role=ClassRole.ROLE_TEACHER)

    draft = start_or_resume(two_classes.teacher_a)
    draft = choose_template(draft, "homework", frozen_now)
    assert draft.asking == "on_behalf_of"
    asking_turn = draft.turns.filter(role="assistant", kind="ask").last()
    assert asking_turn.choices == ["owner_a", "王（teacher_second）", "王（teacher_third）"], \
        "同名老师选项应带用户名区分，不同名的照常只显示姓名"

    draft = handle_text(draft, "王（teacher_third）", frozen_now)
    assert draft.slots["on_behalf_of"] == str(third.pk), "按带用户名的文字应找回对应老师"
    assert draft.asking == "title"

    discard(draft)
    draft = start_or_resume(two_classes.teacher_a)
    draft = choose_template(draft, "homework", frozen_now)
    assert draft.asking == "on_behalf_of"
    draft = handle_text(draft, "王", frozen_now)
    assert draft.asking == "on_behalf_of", "裸名有歧义应继续追问"
    assert "没有找到这位老师" in _last_text(draft)
    asking_turn = draft.turns.filter(role="assistant", kind="ask").last()
    assert "王（teacher_second）" in asking_turn.choices
    assert "王（teacher_third）" in asking_turn.choices
    assert not draft.slots.get("on_behalf_of"), "找不到老师不得写入"


def test_confirm_missing_on_behalf_falls_back_to_ask(two_classes, frozen_now):
    """D-2：confirm 时学委缺代发身份：不发布，退回追问代哪位老师，重选后闭环。"""
    draft = start_or_resume(two_classes.teacher_a)
    draft = choose_template(draft, "homework", frozen_now)
    draft = handle_text(draft, "交作业", frozen_now)
    draft = handle_text(draft, "明天18点", frozen_now)
    assert draft.status == "confirming"
    draft.slots.pop("on_behalf_of")  # 模拟旧草稿/走到卡片后才成为学委
    draft.save(update_fields=["slots"])

    result = confirm(draft, two_classes.teacher_a, now=frozen_now)
    assert result is None, "缺代发身份不得发布"
    assert Notice.objects.count() == 0
    draft.refresh_from_db()
    assert draft.status == "collecting", "草稿应退回收集状态"
    assert draft.asking == "on_behalf_of"
    texts = [t.text for t in draft.turns.filter(role="assistant")]
    assert "请先选择代哪位老师发布" in texts
    asking_turn = draft.turns.filter(role="assistant", kind="ask").last()
    assert asking_turn.text == "代哪位老师发布？"
    assert "owner_a" in asking_turn.choices, "快捷选项应是本班老师"

    draft = handle_text(draft, "owner_a", frozen_now)
    assert draft.status == "confirming", "重选老师后回到确认卡片"
    assert "发布身份：teacher_a代owner_a" in _last_text(draft)


def test_confirm_monitor_without_teachers_blocked(two_classes, frozen_now, django_user_model):
    """D-2：空班学委确认时缺代发身份：不发布，回复本班还没有老师。"""
    from apps.roster import services as roster_services

    empty = roster_services.create_classroom("空班", "EM")
    monitor = django_user_model.objects.create_user("monitor_empty2", password="pw")
    ClassRole.objects.create(classroom=empty, web_user=monitor, role=ClassRole.ROLE_MONITOR)
    draft = AssistantDraft.objects.create(
        user=monitor, classroom=empty, template="homework",
        slots={
            "title": "交作业",
            "due_at": datetime(2026, 11, 28, 10, 0, tzinfo=ZoneInfo("UTC")).isoformat(),
        },
        status="confirming",
    )
    result = confirm(draft, monitor, now=frozen_now)
    assert result is None
    assert Notice.objects.count() == 0
    assert "本班还没有老师，请联系管理员" in _last_text(draft)


def test_edit_on_behalf_reasks_and_updates_card(two_classes, frozen_now, second_teacher):
    """D-3：确认卡片“修改发布身份”：重新追问，换老师后卡片更新、发布按新老师。"""
    draft = start_or_resume(two_classes.teacher_a)
    draft = choose_template(draft, "homework", frozen_now)
    draft = handle_text(draft, "王", frozen_now)
    draft = handle_text(draft, "交作业", frozen_now)
    draft = handle_text(draft, "明天18点", frozen_now)
    assert draft.status == "confirming"
    assert "发布身份：teacher_a代王" in _last_text(draft)

    draft = edit_field(draft, "on_behalf_of", frozen_now)
    assert draft.status == "collecting"
    assert draft.asking == "on_behalf_of"
    asking_turn = draft.turns.filter(role="assistant", kind="ask").last()
    assert asking_turn.text == "代哪位老师发布？"

    draft = handle_text(draft, "owner_a", frozen_now)
    assert draft.status == "confirming"
    assert "发布身份：teacher_a代owner_a" in _last_text(draft), "卡片发布身份应更新为新老师"
    result = confirm(draft, two_classes.teacher_a, now=frozen_now)
    assert result is not None
    assert result.notice.on_behalf_of == two_classes.user_a


def test_edit_on_behalf_rejected_for_teacher_and_single_teacher(two_classes, frozen_now):
    """D-3：老师与单老师班的学委不能修改发布身份。"""
    draft = start_or_resume(two_classes.user_a)
    draft = choose_template(draft, "homework", frozen_now)
    draft = handle_text(draft, "交作业", frozen_now)
    draft = handle_text(draft, "明天18点", frozen_now)
    assert draft.status == "confirming"
    with pytest.raises(FlowError):
        edit_field(draft, "on_behalf_of", frozen_now)

    monitor_draft = start_or_resume(two_classes.teacher_a)
    monitor_draft = choose_template(monitor_draft, "homework", frozen_now)
    monitor_draft = handle_text(monitor_draft, "交作业", frozen_now)
    monitor_draft = handle_text(monitor_draft, "明天18点", frozen_now)
    assert monitor_draft.status == "confirming"
    with pytest.raises(FlowError):
        edit_field(monitor_draft, "on_behalf_of", frozen_now)


def test_confirm_card_shows_edit_on_behalf_button(two_classes, frozen_now, client, second_teacher):
    """D-3：多老师学委的确认卡片带“修改发布身份”按钮，老师的没有。"""
    draft = start_or_resume(two_classes.teacher_a)
    draft = choose_template(draft, "homework", frozen_now)
    draft = handle_text(draft, "王", frozen_now)
    draft = handle_text(draft, "交作业", frozen_now)
    draft = handle_text(draft, "明天18点", frozen_now)
    assert draft.status == "confirming"
    client.force_login(two_classes.teacher_a)
    body = client.get(reverse("assistant-chat")).content.decode()
    assert "修改发布身份" in body

    teacher_draft = start_or_resume(two_classes.user_a)
    teacher_draft = choose_template(teacher_draft, "homework", frozen_now)
    teacher_draft = handle_text(teacher_draft, "交作业", frozen_now)
    teacher_draft = handle_text(teacher_draft, "明天18点", frozen_now)
    client.force_login(two_classes.user_a)
    body = client.get(reverse("assistant-chat")).content.decode()
    assert "修改发布身份" not in body


def test_on_behalf_card_has_detail_link(two_classes, frozen_now, client, student_user):
    """D-15：老师待办代发卡片带“查看详情 ›”链接；点知道了后卡片消失。"""
    draft = start_or_resume(two_classes.teacher_a)
    draft = choose_template(draft, "homework", frozen_now)
    draft = handle_text(draft, "交作业", frozen_now)
    draft = handle_text(draft, "明天18点", frozen_now)
    result = confirm(draft, two_classes.teacher_a, now=frozen_now)

    client.force_login(two_classes.user_a)
    body = client.get(reverse("my-tasks")).content.decode()
    detail_url = reverse("console-notice-detail", args=[two_classes.class_a.pk, result.notice.short_code])
    assert detail_url in body, "代发卡片应有指向通知详情页的链接"
    assert "查看详情 ›" in body
    assert "知道了" in body

    client.post(reverse("teacher-ack", args=[result.notice.pk]))
    body = client.get(reverse("my-tasks")).content.decode()
    assert "teacher_a代您发布了" not in body, "点了知道了以后卡片消失"


@pytest.fixture
def student_user(two_classes, django_user_model):
    user = django_user_model.objects.create_user("stu_delegate", password="pw")
    student = Student.objects.create(student_no="S500", name="代发学生", web_user=user)
    Membership.objects.create(classroom=two_classes.class_a, student=student)
    return user
