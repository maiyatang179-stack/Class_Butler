"""助手对话窗口页面：入口权限、渲染结构、POST 表单与防重复提交。"""

import pytest
from django.urls import reverse

from apps.chat.models import AssistantDraft, AssistantTurn, ChatMessage, DirectMessage
from apps.roster.models import Membership, Student

pytestmark = pytest.mark.django_db


@pytest.fixture
def student_user(two_classes, django_user_model):
    user = django_user_model.objects.create_user("stu_page", password="pw")
    student = Student.objects.create(student_no="S400", name="页面学生", web_user=user)
    Membership.objects.create(classroom=two_classes.class_a, student=student)
    return user


def test_assistant_page_renders_for_manager(two_classes, client):
    client.force_login(two_classes.user_a)
    resp = client.get(reverse("assistant-chat"))
    assert resp.status_code == 200
    body = resp.content.decode()
    assert "班务助手" in body
    assert "交作业" in body and "集合/活动" in body and "考试" in body
    assert 'name="request_id"' in body
    assert 'name="csrfmiddlewaretoken"' in body


def test_assistant_page_404_without_any_class(two_classes, client, django_user_model):
    nobody = django_user_model.objects.create_user("nobody", password="pw")
    client.force_login(nobody)
    resp = client.get(reverse("assistant-chat"))
    assert resp.status_code == 404


def test_template_button_starts_draft(two_classes, client):
    client.force_login(two_classes.user_a)
    resp = client.post(reverse("assistant-chat"), {
        "action": "template", "key": "homework", "request_id": "11111111-1111-1111-1111-111111111111",
    })
    assert resp.status_code == 302
    draft = AssistantDraft.objects.get(user=two_classes.user_a)
    assert draft.template == "homework"
    assert draft.asking == "title"


def test_text_post_fills_slots(two_classes, client):
    client.force_login(two_classes.user_a)
    resp = client.post(reverse("assistant-chat"), {
        "action": "text", "text": "明晚8点到教1-222集合上课",
        "request_id": "22222222-2222-2222-2222-222222222222",
    })
    assert resp.status_code == 302
    draft = AssistantDraft.objects.get(user=two_classes.user_a)
    assert draft.template == "gathering"
    assert draft.status == AssistantDraft.STATUS_CONFIRMING
    body = client.get(reverse("assistant-chat")).content.decode()
    assert "确认发布" in body
    assert "放弃" in body
    assert "修改" in body


def test_duplicate_request_id_only_applies_once(two_classes, client):
    client.force_login(two_classes.user_a)
    payload = {"action": "template", "key": "exam",
               "request_id": "33333333-3333-3333-3333-333333333333"}
    first = client.post(reverse("assistant-chat"), payload)
    assert first.status_code == 302
    payload2 = {"action": "template", "key": "other",
                "request_id": "33333333-3333-3333-3333-333333333333"}
    second = client.post(reverse("assistant-chat"), payload2)
    assert second.status_code == 302
    draft = AssistantDraft.objects.get(user=two_classes.user_a)
    assert draft.template == "exam", "重复 request_id 的第二次提交不得生效"


def test_manager_home_redirects_to_assistant(two_classes, client):
    client.force_login(two_classes.user_a)
    resp = client.get("/")
    assert resp.status_code == 302
    assert resp["Location"] == reverse("assistant-chat")


def test_student_home_still_tasks(two_classes, client, student_user):
    client.force_login(student_user)
    resp = client.get("/")
    assert resp.status_code == 302
    assert resp["Location"] == reverse("my-tasks")


def test_assistant_page_in_room_state(two_classes, client):
    client.force_login(two_classes.user_a)
    body = client.get(reverse("assistant-chat")).content.decode()
    assert "in-room" in body, "助手页手机端应与群聊一致隐藏底部标签栏"
    assert 'href="/tasks/"' in body, "左上角返回按钮应回到待办"


def test_class_switch_discards_open_draft(two_classes, client):
    from apps.roster.models import ClassRole

    ClassRole.objects.create(
        classroom=two_classes.class_b, web_user=two_classes.user_a, role=ClassRole.ROLE_TEACHER
    )
    client.force_login(two_classes.user_a)
    client.post(reverse("assistant-chat"), {
        "action": "template", "key": "homework", "request_id": "44444444-4444-4444-4444-444444444444",
    })
    draft = AssistantDraft.objects.get(user=two_classes.user_a)
    assert draft.template == "homework"
    client.post(reverse("assistant-chat"), {
        "action": "class", "class_id": str(two_classes.class_b.pk),
        "request_id": "55555555-5555-5555-5555-555555555555",
    })
    draft.refresh_from_db()
    assert draft.status == AssistantDraft.STATUS_DISCARDED
    fresh = AssistantDraft.objects.filter(
        user=two_classes.user_a, status=AssistantDraft.STATUS_COLLECTING
    ).get()
    assert fresh.classroom == two_classes.class_b


def test_class_switch_rejects_foreign_class(two_classes, client):
    client.force_login(two_classes.user_a)
    resp = client.post(reverse("assistant-chat"), {
        "action": "class", "class_id": str(two_classes.class_b.pk),
        "request_id": "66666666-6666-6666-6666-666666666666",
    })
    assert resp.status_code == 404
    assert not AssistantDraft.objects.filter(
        user=two_classes.user_a, classroom=two_classes.class_b
    ).exists(), "不得切换到不属于自己的班"


def test_choice_post_uses_quick_option(two_classes, client, monkeypatch):
    """固定 now（D-14：时间相关测试不依赖当前时钟）。"""
    from datetime import UTC, datetime

    import django.utils.timezone as djtz

    now = datetime(2026, 11, 24, 9, 0, tzinfo=UTC)  # 北京 17:00，今天 18:00 未过
    monkeypatch.setattr(djtz, "now", lambda: now)
    client.force_login(two_classes.user_a)
    client.post(reverse("assistant-chat"), {
        "action": "template", "key": "other", "request_id": "77777777-7777-7777-7777-777777777777",
    })
    client.post(reverse("assistant-chat"), {
        "action": "text", "text": "运动会",
        "request_id": "88888888-8888-8888-8888-888888888888",
    })
    draft = AssistantDraft.objects.get(user=two_classes.user_a)
    assert draft.asking == "due_at"
    turn = draft.turns.filter(role=AssistantTurn.ROLE_ASSISTANT).last()
    assert turn.choices
    client.post(reverse("assistant-chat"), {
        "action": "choice", "value": turn.choices[0],
        "request_id": "99999999-9999-9999-9999-999999999999",
    })
    draft.refresh_from_db()
    assert draft.status == AssistantDraft.STATUS_CONFIRMING
    assert draft.slots.get("due_at")


def test_student_gets_404_on_assistant(two_classes, client, student_user):
    client.force_login(student_user)
    assert client.get(reverse("assistant-chat")).status_code == 404


def test_full_gathering_flow_confirms_and_publishes(two_classes, client, student_user):
    from apps.notices.models import Notice

    client.force_login(two_classes.user_a)
    assistant = reverse("assistant-chat")
    client.post(assistant, {
        "action": "template", "key": "gathering",
        "request_id": "aaaaaaa1-0000-0000-0000-000000000001",
    })
    client.post(assistant, {
        "action": "text", "text": "明晚8点到教1-222集合上课",
        "request_id": "aaaaaaa1-0000-0000-0000-000000000002",
    })
    draft = AssistantDraft.objects.get(user=two_classes.user_a)
    assert draft.status == AssistantDraft.STATUS_CONFIRMING, "事项、时间、地点都有，应直接进入确认"
    body = client.get(assistant).content.decode()
    assert "地点：教1-222" in body
    assert "确认发布" in body

    client.post(assistant, {
        "action": "confirm", "request_id": "aaaaaaa1-0000-0000-0000-000000000003",
    })
    notice = Notice.objects.get()
    dm = DirectMessage.objects.get(recipient=student_user, notice=notice)
    assert "地点：教1-222" in dm.text, "学生私聊应带地点"
    group_message = ChatMessage.objects.get(classroom=two_classes.class_a, notice=notice)
    assert group_message.text == "发布了通知：集合上课"

    chat_body = client.get(reverse("class-chat", args=[two_classes.class_a.pk])).content.decode()
    assert "群通知" in chat_body, "班级群出现通知卡片"


def test_double_confirm_with_same_request_id_publishes_once(two_classes, client, student_user):
    from apps.notices.models import Notice

    client.force_login(two_classes.user_a)
    assistant = reverse("assistant-chat")
    client.post(assistant, {
        "action": "template", "key": "gathering",
        "request_id": "bbbbbbb1-0000-0000-0000-000000000001",
    })
    client.post(assistant, {
        "action": "text", "text": "明晚8点到教1-222集合上课",
        "request_id": "bbbbbbb1-0000-0000-0000-000000000002",
    })
    confirm_payload = {
        "action": "confirm", "request_id": "bbbbbbb1-0000-0000-0000-000000000003",
    }
    first = client.post(assistant, confirm_payload)
    assert first.status_code == 302
    second = client.post(assistant, confirm_payload)
    assert second.status_code == 302
    assert Notice.objects.count() == 1, "同一个 request_id 双击确认只生成一条通知"
    assert ChatMessage.objects.filter(notice__isnull=False).count() == 1


def test_edit_forged_field_returns_400(two_classes, client):
    client.force_login(two_classes.user_a)
    assistant = reverse("assistant-chat")
    client.post(assistant, {
        "action": "template", "key": "homework",
        "request_id": "ccccccc1-0000-0000-0000-000000000001",
    })
    client.post(assistant, {
        "action": "text", "text": "提交实训报告",
        "request_id": "ccccccc1-0000-0000-0000-000000000002",
    })
    client.post(assistant, {
        "action": "text", "text": "12月1日 18:00",
        "request_id": "ccccccc1-0000-0000-0000-000000000003",
    })
    draft = AssistantDraft.objects.get(user=two_classes.user_a)
    assert draft.status == AssistantDraft.STATUS_CONFIRMING
    resp = client.post(assistant, {
        "action": "edit", "field": "xxx",
        "request_id": "ccccccc1-0000-0000-0000-000000000004",
    })
    assert resp.status_code == 400, "伪造不存在的字段应返回 400 而不是 500"
    resp = client.post(assistant, {
        "action": "edit", "field": "location",
        "request_id": "ccccccc1-0000-0000-0000-000000000005",
    })
    assert resp.status_code == 400, "交作业模板没有 location 字段，应返回 400"


def test_confirm_card_shows_remind_edit_button(two_classes, client):
    client.force_login(two_classes.user_a)
    assistant = reverse("assistant-chat")
    client.post(assistant, {
        "action": "template", "key": "homework",
        "request_id": "ddddddd1-0000-0000-0000-000000000001",
    })
    client.post(assistant, {
        "action": "text", "text": "提交实训报告",
        "request_id": "ddddddd1-0000-0000-0000-000000000002",
    })
    client.post(assistant, {
        "action": "text", "text": "12月1日 18:00",
        "request_id": "ddddddd1-0000-0000-0000-000000000003",
    })
    body = client.get(assistant).content.decode()
    assert "修改提醒" in body, "确认卡片上应有修改提醒按钮"
    assert "修改提交方式" in body, "交作业模板即使为空也应可补填提交方式"
    assert "修改地点" not in body, "交作业模板不应显示修改地点"


def test_400_request_not_consumed_same_request_id(two_classes, client):
    """A-18：先提交 5000 字（400），再用同一 request_id 提交正常文字应正常处理。"""
    client.force_login(two_classes.user_a)
    assistant = reverse("assistant-chat")
    same_id = "eeeeeee1-0000-0000-0000-000000000001"
    resp = client.post(assistant, {"action": "text", "text": "超" * 5000, "request_id": same_id})
    assert resp.status_code == 400
    from apps.chat.models import AssistantRequest

    assert not AssistantRequest.objects.filter(user=two_classes.user_a, request_id=same_id).exists(), (
        "返回 400 时请求号不能被占用"
    )
    resp = client.post(assistant, {
        "action": "text", "text": "提交实验报告", "request_id": same_id,
    })
    assert resp.status_code == 302
    draft = AssistantDraft.objects.get(user=two_classes.user_a)
    assert draft.slots.get("title") == "提交实验报告", "同一 request_id 的正常提交应被处理"


def test_past_time_shows_quick_choices_and_restart(two_classes, client, monkeypatch):
    """B-1/B-2：过去时间重新追问显示快捷选项，追问中有“重新开始”按钮。"""
    from datetime import UTC, datetime

    import django.utils.timezone as djtz

    now = datetime(2026, 11, 24, 14, 0, tzinfo=UTC)  # 北京时间 22:00
    monkeypatch.setattr(djtz, "now", lambda: now)
    client.force_login(two_classes.user_a)
    assistant = reverse("assistant-chat")

    client.post(assistant, {
        "action": "text", "text": "今天早上7点交实验报告",
        "request_id": "ffff0000-0000-0000-0000-000000000001",
    })
    body = client.get(assistant).content.decode()
    assert "这个时间已经过去了" in body
    assert "明天 18:00" in body, "过去时间重新追问应显示快捷选项按钮"
    assert "今天 18:00" not in body, "D-14：已过的今天 18:00 不再出现在快捷选项"
    assert "重新开始" in body, "追问过程中应有“重新开始”按钮"
    assert "放弃</button>" not in body, "确认卡片上的“放弃”按钮应删除"

    client.post(assistant, {
        "action": "text", "text": "看不懂的时间",
        "request_id": "ffff0000-0000-0000-0000-000000000002",
    })
    body = client.get(assistant).content.decode()
    assert "没看懂这个时间" in body
    assert "明天 18:00" in body, "时间没看懂重新追问时快捷选项依然可见"


def test_restart_button_discards_open_draft(two_classes, client):
    """B-1：标题栏“重新开始”执行 discard，之后可开始新草稿。"""
    client.force_login(two_classes.user_a)
    assistant = reverse("assistant-chat")
    client.post(assistant, {
        "action": "text", "text": "提交实验报告",
        "request_id": "ffff0001-0000-0000-0000-000000000001",
    })
    draft = AssistantDraft.objects.filter(user=two_classes.user_a).order_by("-pk").first()
    assert draft.status == AssistantDraft.STATUS_COLLECTING

    client.post(assistant, {
        "action": "discard", "request_id": "ffff0001-0000-0000-0000-000000000002",
    })
    draft.refresh_from_db()
    assert draft.status == AssistantDraft.STATUS_DISCARDED

    client.post(assistant, {
        "action": "text", "text": "交作业",
        "request_id": "ffff0001-0000-0000-0000-000000000003",
    })
    fresh = AssistantDraft.objects.filter(
        user=two_classes.user_a, status=AssistantDraft.STATUS_COLLECTING
    ).order_by("-pk").first()
    assert fresh.pk != draft.pk, "放弃后可以开始新草稿"


def test_confirming_draft_without_card_regenerates_card(two_classes, client, monkeypatch):
    """B-8：kind 迁移前的旧草稿（无 card 消息）打开页面时自动补发确认卡片。"""
    from datetime import UTC, datetime

    import django.utils.timezone as djtz
    from django.urls import reverse

    from apps.workflows.assistant_flow import choose_template, handle_text, start_or_resume

    now = datetime(2026, 11, 24, 14, 0, tzinfo=UTC)
    monkeypatch.setattr(djtz, "now", lambda: now)
    draft = start_or_resume(two_classes.user_a)
    draft = choose_template(draft, "other", now)
    draft = handle_text(draft, "交实验报告", now)
    draft = handle_text(draft, "12月1日 18:00", now)
    assert draft.status == AssistantDraft.STATUS_CONFIRMING
    draft.turns.filter(kind=AssistantTurn.KIND_CARD).delete()

    client.force_login(two_classes.user_a)
    body = client.get(reverse("assistant-chat")).content.decode()
    assert "确认发布" in body, "缺卡片时应自动补发，恢复确认发布按钮"
    assert "交实验报告" in body
    card = draft.turns.filter(kind=AssistantTurn.KIND_CARD).last()
    assert card is not None and card.text.startswith("班级：")

    resp = client.post(reverse("assistant-chat"), {
        "action": "confirm", "request_id": "eeee0002-0000-0000-0000-000000000001",
    })
    assert resp.status_code == 302
    draft.refresh_from_db()
    assert draft.status == AssistantDraft.STATUS_PUBLISHED


def test_old_quick_choices_not_clickable_after_answer(two_classes, client):
    """C-1：进入地点追问后，页面上不再有时间快捷按钮。"""
    client.force_login(two_classes.user_a)
    assistant = reverse("assistant-chat")
    client.post(assistant, {
        "action": "template", "key": "gathering",
        "request_id": "a0000000-0000-0000-0000-000000000001",
    })
    client.post(assistant, {
        "action": "text", "text": "运动会动员",
        "request_id": "a0000000-0000-0000-0000-000000000002",
    })
    client.post(assistant, {
        "action": "choice", "value": "明天 18:00",
        "request_id": "a0000000-0000-0000-0000-000000000003",
    })
    draft = AssistantDraft.objects.get(user=two_classes.user_a)
    assert draft.asking == "location", "应正在追问地点"
    body = client.get(assistant).content.decode()
    assert 'value="今天 18:00"' not in body, "旧追问下的时间快捷按钮不应再显示"
    assert 'value="明天 18:00"' not in body, "已选过的选项按钮不应再显示"
    assert 'value="本周五 18:00"' not in body


def test_forged_stale_choice_rejected(two_classes, client):
    """C-1：伪造提交旧选项，不写入 slots，回复已过期。"""
    client.force_login(two_classes.user_a)
    assistant = reverse("assistant-chat")
    client.post(assistant, {
        "action": "template", "key": "gathering",
        "request_id": "a0000001-0000-0000-0000-000000000001",
    })
    client.post(assistant, {
        "action": "text", "text": "运动会动员",
        "request_id": "a0000001-0000-0000-0000-000000000002",
    })
    client.post(assistant, {
        "action": "choice", "value": "明天 18:00",
        "request_id": "a0000001-0000-0000-0000-000000000003",
    })
    draft = AssistantDraft.objects.get(user=two_classes.user_a)
    assert draft.asking == "location"

    resp = client.post(assistant, {
        "action": "choice", "value": "今天 18:00",
        "request_id": "a0000001-0000-0000-0000-000000000004",
    })
    assert resp.status_code == 302
    draft.refresh_from_db()
    assert not draft.slots.get("location"), "过期选项不得写进地点"
    assert draft.asking == "location"
    body = client.get(assistant).content.decode()
    assert "这个选项已过期" in body

def test_confirm_card_audience_edit_button_follows_plan(two_classes, client, monkeypatch):
    """6A：有 active 方案时确认卡片显示“修改对象”，没有方案时不显示且 edit 返回 400。"""
    from datetime import UTC, datetime

    import django.utils.timezone as djtz

    from apps.roster.models import Team, TeamPlan

    now = datetime(2026, 11, 24, 14, 0, tzinfo=UTC)
    monkeypatch.setattr(djtz, "now", lambda: now)
    client.force_login(two_classes.user_a)
    assistant = reverse("assistant-chat")
    client.post(assistant, {
        "action": "template", "key": "other",
        "request_id": "b0000001-0000-0000-0000-000000000001",
    })
    client.post(assistant, {
        "action": "text", "text": "小组讨论",
        "request_id": "b0000001-0000-0000-0000-000000000002",
    })
    client.post(assistant, {
        "action": "text", "text": "12月1日 18:00",
        "request_id": "b0000001-0000-0000-0000-000000000003",
    })
    draft = AssistantDraft.objects.get(user=two_classes.user_a)
    assert draft.status == AssistantDraft.STATUS_CONFIRMING

    body = client.get(assistant).content.decode()
    assert "修改对象" not in body, "没有长期小组方案时不应显示修改对象"
    resp = client.post(assistant, {
        "action": "edit", "field": "audience",
        "request_id": "b0000001-0000-0000-0000-000000000004",
    })
    assert resp.status_code == 400, "没有方案时修改对象应返回 400"

    plan = TeamPlan.objects.create(
        classroom=two_classes.class_a, title="长期小组", mode="fixed", active=True
    )
    Team.objects.create(plan=plan, name="第一组", sort=0)
    body = client.get(assistant).content.decode()
    assert "修改对象" in body, "有 active 方案时确认卡片应有修改对象按钮"
