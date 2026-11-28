"""班务助手对话流程：猜模板、逐项追问、时间校验、确认发布。"""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest
from django.utils import timezone as djtz

from apps.chat.models import AssistantDraft, AssistantTurn, ChatMessage, DirectMessage
from apps.roster.models import Membership, Student
from apps.workflows.assistant_flow import (
    FlowError,
    choose_class,
    choose_template,
    confirm,
    discard,
    edit_field,
    handle_text,
    start_or_resume,
)
from apps.workflows.assistant_flow import (
    extract_title as _extract_title,
)
from apps.workflows.assistant_flow import (
    parse_when as _parse_when,
)

pytestmark = pytest.mark.django_db

_NOW = datetime(2026, 11, 23, 9, 0, 0, tzinfo=UTC)  # 周一 17:00 北京时间


@pytest.fixture
def frozen_now(monkeypatch):
    monkeypatch.setattr(djtz, "now", lambda: _NOW)
    return _NOW


@pytest.fixture
def student_user(two_classes, django_user_model):
    user = django_user_model.objects.create_user("stu_flow", password="pw")
    student = Student.objects.create(student_no="S300", name="流程学生", web_user=user)
    Membership.objects.create(classroom=two_classes.class_a, student=student)
    return user


def _bind_accounts(classroom, exclude_nos: set = ()) -> list:
    """给班级名册学生批量绑定网站账号（跳过 exclude_nos 学号），返回用户列表。"""
    from django.contrib.auth.models import User

    users = []
    rows = Membership.objects.filter(
        classroom=classroom, active=True
    ).select_related("student")
    for row in rows:
        if row.student.student_no in exclude_nos:
            continue
        user = User.objects.create_user(
            f"acct_{row.student.student_no.lower()}", password="pw"
        )
        row.student.web_user = user
        row.student.save(update_fields=["web_user"])
        users.append(user)
    return users


def _start(two_classes, now):
    return start_or_resume(two_classes.user_a)


def _last_assistant_text(draft):
    return draft.turns.filter(role=AssistantTurn.ROLE_ASSISTANT).last().text


def _last_choices(draft):
    return draft.turns.filter(role=AssistantTurn.ROLE_ASSISTANT).last().choices


def test_start_or_resume_auto_selects_single_class(two_classes, frozen_now):
    draft = _start(two_classes, frozen_now)
    assert draft.classroom == two_classes.class_a
    assert draft.status == AssistantDraft.STATUS_COLLECTING
    draft2 = start_or_resume(two_classes.user_a)
    assert draft2.pk == draft.pk


def test_start_or_resume_keeps_class_for_multi_class_manager(two_classes, frozen_now):
    from apps.roster.models import ClassRole
    from apps.workflows.assistant_flow import start_or_resume as start

    both = two_classes.user_a
    ClassRole.objects.create(classroom=two_classes.class_b, web_user=both, role=ClassRole.ROLE_MONITOR)
    draft = start(both)
    assert draft.classroom is None
    greeting = draft.turns.filter(role=AssistantTurn.ROLE_ASSISTANT).first().text
    assert "先在右上角选一个班级" in greeting, "多班未选班时问候语应引导选班"


def test_handle_text_guesses_template_from_keywords(two_classes, frozen_now):
    draft = _start(two_classes, frozen_now)
    draft = handle_text(draft, "明天交作业", frozen_now)
    assert draft.template == "homework"
    draft2 = start_or_resume(two_classes.user_b)
    draft2 = handle_text(draft2, "填问卷", frozen_now)
    assert draft2.template == "signup"


def test_follow_ups_ask_one_field_at_a_time_in_order(two_classes, frozen_now):
    draft = _start(two_classes, frozen_now)
    draft = choose_template(draft, "homework", frozen_now)
    assert draft.asking == "title"
    draft = handle_text(draft, "提交实训报告", frozen_now)
    assert draft.asking == "due_at"
    assert _last_choices(draft) == ["今天 18:00", "明天 18:00", "本周五 18:00"]
    draft = handle_text(draft, "11月26日 18:00", frozen_now)
    assert draft.status == AssistantDraft.STATUS_CONFIRMING
    card = _last_assistant_text(draft)
    assert "事项：提交实训报告" in card
    assert "提醒：截止前 2 小时（默认）" in card
    assert "已按默认设置" not in card, "A-20：提醒只显示一行"


def test_unparsable_time_asks_same_field_again(two_classes, frozen_now):
    draft = _start(two_classes, frozen_now)
    draft = choose_template(draft, "other", frozen_now)
    draft = handle_text(draft, "运动会", frozen_now)
    assert draft.asking == "due_at"
    draft = handle_text(draft, "尽快", frozen_now)
    assert draft.asking == "due_at"
    assert "没看懂这个时间" in _last_assistant_text(draft)


def test_past_time_is_rejected(two_classes, frozen_now):
    draft = _start(two_classes, frozen_now)
    draft = choose_template(draft, "other", frozen_now)
    draft = handle_text(draft, "运动会", frozen_now)
    draft = handle_text(draft, "2026年11月1日 8:00", frozen_now)
    assert draft.status == AssistantDraft.STATUS_COLLECTING
    assert draft.asking == "due_at"
    assert "这个时间已经过去了" in _last_assistant_text(draft)


def test_no_year_past_date_rolls_to_next_year(two_classes, frozen_now):
    """A-14：没写年份且日期已过时算明年，不算过去。"""
    draft = _start(two_classes, frozen_now)
    draft = choose_template(draft, "other", frozen_now)
    draft = handle_text(draft, "运动会", frozen_now)
    draft = handle_text(draft, "1月5日 18:00", frozen_now)
    assert draft.status == AssistantDraft.STATUS_CONFIRMING
    assert draft.slots["due_at"].startswith("2027-01-05")


def test_edit_field_returns_to_collecting_for_one_field(two_classes, frozen_now):
    draft = _start(two_classes, frozen_now)
    draft = choose_template(draft, "homework", frozen_now)
    draft = handle_text(draft, "提交实训报告", frozen_now)
    draft = handle_text(draft, "11月26日 18:00", frozen_now)
    assert draft.status == AssistantDraft.STATUS_CONFIRMING
    draft = edit_field(draft, "due_at", frozen_now)
    assert draft.status == AssistantDraft.STATUS_COLLECTING
    assert draft.asking == "due_at"
    draft = handle_text(draft, "11月27日 18:00", frozen_now)
    assert draft.status == AssistantDraft.STATUS_CONFIRMING
    draft.refresh_from_db()
    assert draft.slots["due_at"].startswith("2026-11-27T")


def test_confirm_publishes_once(two_classes, frozen_now, student_user):
    from apps.notices.models import Notice

    draft = _start(two_classes, frozen_now)
    draft = choose_template(draft, "homework", frozen_now)
    draft = handle_text(draft, "提交实训报告", frozen_now)
    draft = handle_text(draft, "11月26日 18:00", frozen_now)
    result = confirm(draft, two_classes.user_a)
    again = confirm(draft, two_classes.user_a)
    assert again.notice == result.notice
    assert Notice.objects.count() == 1
    assert ChatMessage.objects.filter(notice=result.notice).count() == 1
    draft.refresh_from_db()
    assert draft.status == AssistantDraft.STATUS_PUBLISHED


def test_confirm_without_permission_fails(two_classes, frozen_now, student_user):
    from apps.notices.models import Notice

    draft = _start(two_classes, frozen_now)
    draft = choose_template(draft, "other", frozen_now)
    draft = handle_text(draft, "运动会", frozen_now)
    draft = handle_text(draft, "11月26日 18:00", frozen_now)
    with pytest.raises(FlowError) as exc:
        confirm(draft, two_classes.user_b)
    assert exc.value.code == "PUBLISH_FORBIDDEN"
    assert Notice.objects.count() == 0
    assert ChatMessage.objects.count() == 0


def test_full_gathering_flow_publishes_with_details(two_classes, frozen_now, student_user):
    draft = _start(two_classes, frozen_now)
    draft = handle_text(draft, "明晚8点到教1-222集合上课", frozen_now)
    assert draft.template == "gathering"
    assert draft.status == AssistantDraft.STATUS_CONFIRMING
    card = _last_assistant_text(draft)
    assert "事项：集合上课" in card
    assert "地点：教1-222" in card

    result = confirm(draft, two_classes.user_a)
    notice = result.notice
    assert notice.template == "gathering"
    revision = notice.noticerevision_set.get(revision=1)
    assert revision.details["location"] == "教1-222"

    group_message = ChatMessage.objects.get(classroom=two_classes.class_a, notice=notice)
    assert group_message.text == "发布了通知：集合上课"
    assert group_message.is_request is False

    dm = DirectMessage.objects.get(recipient=student_user, notice=notice, kind="new")
    assert "地点：教1-222" in dm.text
    assert result.sent == 8


def _publish_homework_notice(two_classes, frozen_now):
    draft = _start(two_classes, frozen_now)
    draft = choose_template(draft, "homework", frozen_now)
    draft = handle_text(draft, "提交实训报告", frozen_now)
    draft = handle_text(draft, "11月26日 18:00", frozen_now)
    result = confirm(draft, two_classes.user_a)
    return draft, result


def _published_text(draft):
    return draft.turns.filter(kind=AssistantTurn.KIND_PUBLISHED).last().text


def test_publish_result_text_counts_assignments_all_with_accounts(
    two_classes, frozen_now
):
    _bind_accounts(two_classes.class_a)
    draft, result = _publish_homework_notice(two_classes, frozen_now)
    assert result.sent == 7
    assert _published_text(draft) == "已发布给 7 位同学，并在物流一班群里发了通知。"
    assert "还没有网站账号" not in _published_text(draft)


def test_publish_result_text_lists_students_without_accounts(
    two_classes, frozen_now
):
    _bind_accounts(two_classes.class_a, exclude_nos={"007"})
    draft, result = _publish_homework_notice(two_classes, frozen_now)
    assert result.sent == 7
    assert _published_text(draft) == (
        "已发布给 7 位同学，并在物流一班群里发了通知。"
        "其中 1 位（陈小零）还没有网站账号，暂时收不到私聊。"
    )
    dm_count = DirectMessage.objects.filter(
        notice=result.notice, kind="new"
    ).count()
    assert dm_count == 6, "私聊条数（6）与待办人数（7）口径分离"


def test_publish_result_text_caps_name_list_at_three(two_classes, frozen_now):
    _bind_accounts(
        two_classes.class_a, exclude_nos={"007", "S001", "S002", "S003", "S004"}
    )
    draft, result = _publish_homework_notice(two_classes, frozen_now)
    assert result.sent == 7
    assert _published_text(draft) == (
        "已发布给 7 位同学，并在物流一班群里发了通知。"
        "其中 5 位（陈小零等 5 位）还没有网站账号，暂时收不到私聊。"
    )


def test_discard_marks_draft_discarded(two_classes, frozen_now):
    draft = _start(two_classes, frozen_now)
    draft = choose_template(draft, "other", frozen_now)
    draft = discard(draft)
    assert draft.status == AssistantDraft.STATUS_DISCARDED
    fresh = start_or_resume(two_classes.user_a)
    assert fresh.pk != draft.pk


def test_choose_class_rejects_user_without_permission(two_classes, frozen_now):
    draft = start_or_resume(two_classes.user_b)
    with pytest.raises(FlowError) as exc:
        choose_class(draft, two_classes.class_a)
    assert exc.value.code == "CHOOSE_CLASS_FORBIDDEN"



def test_reminder_before_past_dropped(two_classes, frozen_now, student_user):
    from datetime import timedelta

    draft = _start(two_classes, frozen_now)
    draft = choose_template(draft, "homework", frozen_now)
    draft = handle_text(draft, "提交实训报告", frozen_now)
    due = _NOW + timedelta(minutes=30)
    draft.slots["due_at"] = due.isoformat()
    draft.status = AssistantDraft.STATUS_CONFIRMING
    draft.save(update_fields=["slots", "status"])
    result = confirm(draft, two_classes.user_a)
    revision = result.notice.noticerevision_set.get(revision=1)
    assert revision.remind_at is None


_TZ = "Asia/Shanghai"
_NOW_TUE = datetime(2026, 11, 24, 10, 0, tzinfo=ZoneInfo("Asia/Shanghai"))


PARSE_CASES = [
    ("下周一 9点", datetime(2026, 11, 30, 9, 0)),
    ("本周五 18:00", datetime(2026, 11, 27, 18, 0)),
    ("后天上午10点半", datetime(2026, 11, 26, 10, 30)),
    ("明天下午3点一刻", datetime(2026, 11, 25, 15, 15)),
    ("明天下午3点三刻", datetime(2026, 11, 25, 15, 45)),
    ("明天24点", datetime(2026, 11, 26, 0, 0)),
    ("今晚12点", datetime(2026, 11, 25, 0, 0)),
    ("明天25点", None),
    ("8点60", None),
    ("晚上8点前交", datetime(2026, 11, 24, 20, 0)),
    ("8点", datetime(2026, 11, 25, 8, 0)),
    ("注意以下3点", None),
    ("点名", None),
    ("1月5日 18:00", datetime(2027, 1, 5, 18, 0)),
    ("2026年1月5日 18:00", datetime(2026, 1, 5, 18, 0)),
]


@pytest.mark.parametrize("text,expected", PARSE_CASES)
def test_parse_when_table(text, expected):
    parsed = _parse_when(text, _NOW_TUE, _TZ)
    if expected is None:
        assert parsed is None, f"{text} 不应被解析为时间"
    else:
        assert parsed is not None, f"{text} 应被解析为时间"
        local = _local(parsed)
        assert (local.year, local.month, local.day, local.hour, local.minute) == (
            expected.year, expected.month, expected.day, expected.hour, expected.minute
        ), f"{text} 解析为 {local}，应为 {expected}"


def _local(dt):
    return dt.astimezone(ZoneInfo("Asia/Shanghai"))


def test_extract_title_leaves_no_time_debris():
    assert _extract_title("后天上午10点半集合") == "集合"
    assert _extract_title("明天下午3点一刻交材料") == "交材料"
    assert _extract_title("晚上8点前交") == "交"
    assert "半" not in _extract_title("后天上午10点半集合")
    assert "点名" == _extract_title("点名")


def test_remind_before_edit_parse_and_confirm(two_classes, frozen_now, student_user):
    draft = _start(two_classes, frozen_now)
    draft = choose_template(draft, "homework", frozen_now)
    draft = handle_text(draft, "提交实训报告", frozen_now)
    draft = handle_text(draft, "11月26日 18:00", frozen_now)
    assert draft.status == AssistantDraft.STATUS_CONFIRMING

    draft = edit_field(draft, "remind_before", frozen_now)
    assert draft.asking == "remind_before"
    assert draft.status == AssistantDraft.STATUS_COLLECTING
    assert _last_choices(draft) == ["提前 1 小时", "提前 2 小时", "提前 1 天", "不提醒"]

    draft = handle_text(draft, "3小时", frozen_now)
    assert draft.status == AssistantDraft.STATUS_CONFIRMING
    assert draft.slots["remind_before"] == 180
    card = _last_assistant_text(draft)
    assert "提醒：截止前 3 小时" in card
    assert "（默认）" not in card, "用户改过提醒后不应带“（默认）”"

    result = confirm(draft, two_classes.user_a)
    revision = result.notice.noticerevision_set.get(revision=1)
    due = datetime.fromisoformat(draft.slots["due_at"])
    assert revision.remind_at is not None
    assert (due - revision.remind_at).total_seconds() == 180 * 60


def test_remind_no_reminder_stores_zero(two_classes, frozen_now, student_user):
    draft = _start(two_classes, frozen_now)
    draft = choose_template(draft, "homework", frozen_now)
    draft = handle_text(draft, "提交实训报告", frozen_now)
    draft = handle_text(draft, "11月26日 18:00", frozen_now)
    draft = edit_field(draft, "remind_before", frozen_now)
    draft = handle_text(draft, "不提醒", frozen_now)
    assert draft.status == AssistantDraft.STATUS_CONFIRMING
    assert draft.slots["remind_before"] == 0
    card = _last_assistant_text(draft)
    assert "提醒：不提醒" in card
    result = confirm(draft, two_classes.user_a)
    revision = result.notice.noticerevision_set.get(revision=1)
    assert revision.remind_at is None


def test_remind_quick_choice_text_is_parsed(two_classes, frozen_now):
    from apps.workflows.assistant_flow import parse_remind

    assert parse_remind("提前 1 小时") == 60
    assert parse_remind("提前 1 天") == 1440
    assert parse_remind("30分钟") == 30
    assert parse_remind("2小时") == 120
    assert parse_remind("不提醒") == 0
    assert parse_remind("尽快") is None
    assert parse_remind("提前 5 天") is None


def test_remind_parse_failure_reasks_same_field(two_classes, frozen_now):
    draft = _start(two_classes, frozen_now)
    draft = choose_template(draft, "homework", frozen_now)
    draft = handle_text(draft, "提交实训报告", frozen_now)
    draft = handle_text(draft, "11月26日 18:00", frozen_now)
    draft = edit_field(draft, "remind_before", frozen_now)
    draft = handle_text(draft, "尽快", frozen_now)
    assert draft.asking == "remind_before", "解析失败应继续追问提醒"
    assert "没看懂这个提醒设置" in _last_assistant_text(draft)
    assert draft.slots.get("remind_before") != "尽快", "不能把原文存进 slots"


def test_edit_field_rejects_unknown_or_missing_field(two_classes, frozen_now):
    draft = _start(two_classes, frozen_now)
    draft = choose_template(draft, "homework", frozen_now)
    draft = handle_text(draft, "提交实训报告", frozen_now)
    draft = handle_text(draft, "11月26日 18:00", frozen_now)
    with pytest.raises(FlowError) as exc:
        edit_field(draft, "xxx", frozen_now)
    assert exc.value.code == "UNKNOWN_FIELD"
    with pytest.raises(FlowError) as exc:
        edit_field(draft, "location", frozen_now)
    assert exc.value.code == "UNKNOWN_FIELD"


def test_homework_submit_method_can_be_filled_when_empty(two_classes, frozen_now, student_user):
    draft = _start(two_classes, frozen_now)
    draft = choose_template(draft, "homework", frozen_now)
    draft = handle_text(draft, "提交实训报告", frozen_now)
    draft = handle_text(draft, "11月26日 18:00", frozen_now)
    draft = edit_field(draft, "submit_method", frozen_now)
    assert draft.asking == "submit_method", "提交方式为空也应可修改"
    draft = handle_text(draft, "学习通拍照提交", frozen_now)
    assert draft.status == AssistantDraft.STATUS_CONFIRMING
    result = confirm(draft, two_classes.user_a)
    revision = result.notice.noticerevision_set.get(revision=1)
    assert revision.details["submit_method"] == "学习通拍照提交"


def test_turn_kinds_are_recorded(two_classes, frozen_now, student_user):
    draft = _start(two_classes, frozen_now)
    draft = choose_template(draft, "homework", frozen_now)
    ask_turn = draft.turns.filter(kind=AssistantTurn.KIND_ASK).last()
    assert ask_turn is not None and ask_turn.text == "要通知的事项是什么？"
    draft = handle_text(draft, "提交实训报告", frozen_now)
    draft = handle_text(draft, "11月26日 18:00", frozen_now)
    card_turn = draft.turns.filter(kind=AssistantTurn.KIND_CARD).last()
    assert card_turn is not None and card_turn.text.startswith("班级：")
    reply_turn = draft.turns.filter(kind=AssistantTurn.KIND_REPLY).last()
    assert reply_turn is not None, "普通问候语应记为 reply"
    result = confirm(draft, two_classes.user_a)
    published_turn = draft.turns.filter(kind=AssistantTurn.KIND_PUBLISHED).last()
    assert published_turn is not None and str(result.sent) in published_turn.text


def test_confirm_rejects_expired_card_time(two_classes, frozen_now, student_user):
    """A-16：卡片生成后时间已过，确认时不发布、退回追问时间。"""
    draft = _start(two_classes, frozen_now)
    draft = choose_template(draft, "homework", frozen_now)
    draft = handle_text(draft, "提交实训报告", frozen_now)
    draft = handle_text(draft, "11月26日 18:00", frozen_now)
    assert draft.status == AssistantDraft.STATUS_CONFIRMING

    from datetime import timedelta as _td

    later = frozen_now + _td(days=5)
    result = confirm(draft, two_classes.user_a, now=later)
    assert result is None, "时间已过不应发布"
    from apps.notices.models import Notice

    assert Notice.objects.count() == 0
    draft.refresh_from_db()
    assert draft.status == AssistantDraft.STATUS_COLLECTING
    assert draft.asking == "due_at"
    assert "这个时间已经过去了" in _last_assistant_text(draft)


def test_confirm_after_rejection_works_with_new_time(two_classes, frozen_now, student_user):
    draft = _start(two_classes, frozen_now)
    draft = choose_template(draft, "homework", frozen_now)
    draft = handle_text(draft, "提交实训报告", frozen_now)
    draft = handle_text(draft, "11月26日 18:00", frozen_now)
    from datetime import timedelta as _td

    later = frozen_now + _td(days=5)
    assert confirm(draft, two_classes.user_a, now=later) is None
    draft = handle_text(draft, "12月10日 18:00", later)
    assert draft.status == AssistantDraft.STATUS_CONFIRMING
    result = confirm(draft, two_classes.user_a, now=later)
    assert result is not None and result.notice is not None


def test_past_time_keeps_extracted_title_and_location(two_classes, frozen_now):
    """B-3：第一句时间已过时，事项与地点先写进 slots 再追问时间。"""
    draft = _start(two_classes, frozen_now)
    draft = choose_template(draft, "other", frozen_now)
    draft = handle_text(draft, "今天早上7点交实验报告", frozen_now)
    assert draft.asking == "due_at"
    assert draft.slots.get("title") == "交实验报告", "事项应保留，不再重新追问"
    draft = handle_text(draft, "11月27日 18:00", frozen_now)
    assert draft.status == AssistantDraft.STATUS_CONFIRMING
    assert draft.slots["title"] == "交实验报告"


def test_past_time_keeps_location_too(two_classes, frozen_now):
    draft = _start(two_classes, frozen_now)
    draft = handle_text(draft, "今天早上7点到教1-222集合上课", frozen_now)
    assert draft.template == "gathering"
    assert draft.asking == "due_at"
    assert draft.slots.get("title") == "集合上课"
    assert draft.slots.get("location") == "教1-222"
    draft = handle_text(draft, "11月27日 18:00", frozen_now)
    assert draft.status == AssistantDraft.STATUS_CONFIRMING


def test_extract_title_strips_leading_qian():
    """“X点前”的“前/之前/以前”跟随时间一起去掉；事项开头的字不动（C-2）。"""
    assert _extract_title("晚上8点前交作业") == "交作业"
    assert _extract_title("今晚11点前收集身份证复印件") == "收集身份证复印件"
    assert _extract_title("明天9点之前交表") == "交表"
    assert _extract_title("以前的活动记录") == "以前的活动记录", "开头无时间的“以前”不动"
    assert _extract_title("前台领取材料明天9点") == "前台领取材料", "“前台”的“前”不动"


def test_this_week_past_weekday_is_past(two_classes, frozen_now):
    """B-7：带“本/这”的星期已过按过去处理；不带前缀的顺延下周。"""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    tz = "Asia/Shanghai"
    tuesday = datetime(2026, 11, 24, 10, 0, tzinfo=ZoneInfo(tz))
    this_monday = _parse_when("这周一 9点", tuesday, tz)
    assert this_monday is not None and this_monday <= tuesday, "这周一(11-23)已过应解析为过去"
    ben_monday = _parse_when("本周一 9点", tuesday, tz)
    assert ben_monday is not None and ben_monday <= tuesday
    plain_monday = _parse_when("周一 9点", tuesday, tz)
    assert plain_monday is not None and plain_monday > tuesday, "不带前缀的周一应顺延到下周(11-30)"
    local = plain_monday.astimezone(ZoneInfo(tz))
    assert (local.month, local.day) == (11, 30)
    draft = _start(two_classes, tuesday)
    draft = choose_template(draft, "other", tuesday)
    draft = handle_text(draft, "运动会", tuesday)
    draft = handle_text(draft, "这周一 9点", tuesday)
    assert draft.asking == "due_at", "这周一已过应按过去时间重新追问"
    assert "这个时间已经过去了" in _last_assistant_text(draft)


def test_effective_remind_falls_back_when_default_too_late(two_classes, frozen_now, student_user):
    """B-5：今晚 23 点截止的收材料，默认 1 天来不及，降档为 2 小时。"""
    from apps.workflows.assistant_flow import confirmation_card

    draft = _start(two_classes, frozen_now)
    draft = choose_template(draft, "materials", frozen_now)
    draft = handle_text(draft, "今晚11点前收集身份证复印件", frozen_now)
    assert draft.asking == "materials", "时间已过前事项已保留，接下来追问材料"
    assert draft.slots.get("title") == "收集身份证复印件", "事项不带“前”字"
    draft = handle_text(draft, "身份证复印件", frozen_now)
    assert draft.status == AssistantDraft.STATUS_CONFIRMING
    card = confirmation_card(draft, frozen_now)
    assert "提醒：截止前 2 小时（离截止不足 1 天，已自动调整）" in card
    assert "截止前 1 天（默认）" not in card

    result = confirm(draft, two_classes.user_a, now=frozen_now)
    revision = result.notice.noticerevision_set.get(revision=1)
    due = datetime.fromisoformat(draft.slots["due_at"])
    assert revision.remind_at is not None
    assert abs((due - revision.remind_at).total_seconds() - 120 * 60) < 1, "remind_at 应为截止前 2 小时"


def test_manual_remind_too_late_also_adjusts(two_classes, frozen_now, student_user):
    """B-5：老师手动设置来不及的提醒也自动降档并在卡片说明。"""
    from apps.workflows.assistant_flow import confirmation_card

    draft = _start(two_classes, frozen_now)
    draft = choose_template(draft, "homework", frozen_now)
    draft = handle_text(draft, "交实验报告", frozen_now)
    draft = handle_text(draft, "今晚11点半", frozen_now)
    assert draft.status == AssistantDraft.STATUS_CONFIRMING
    draft = edit_field(draft, "remind_before", frozen_now)
    draft = handle_text(draft, "提前 1 天", frozen_now)
    assert draft.status == AssistantDraft.STATUS_CONFIRMING
    card = confirmation_card(draft, frozen_now)
    assert "已自动调整" in card
    result = confirm(draft, two_classes.user_a, now=frozen_now)
    revision = result.notice.noticerevision_set.get(revision=1)
    assert revision.remind_at is not None
    due = datetime.fromisoformat(draft.slots["due_at"])
    assert abs((due - revision.remind_at).total_seconds() - 120 * 60) < 1


def test_student_task_list_shows_kai_shi(two_classes, frozen_now, student_user, client):
    """B-6：学生待办里集合通知显示“开始”。"""
    from django.urls import reverse

    draft = _start(two_classes, frozen_now)
    draft = handle_text(draft, "后天下午3点到教1-222集合开班会", frozen_now)
    assert draft.status == AssistantDraft.STATUS_CONFIRMING
    confirm(draft, two_classes.user_a, now=frozen_now)

    client.force_login(student_user)
    body = client.get(reverse("my-tasks")).content.decode()
    assert "开始 " in body, "集合通知的待办卡片应显示“开始 …”"
    assert "开班会" in body


_C2_CASES = [
    ("前台领取材料明天9点", datetime(2026, 11, 25, 9, 0), "前台领取材料"),
    ("周五之前交报告", datetime(2026, 11, 27, 18, 0), "交报告"),
    ("下周一前交表", datetime(2026, 11, 30, 18, 0), "交表"),
    ("明天交表", datetime(2026, 11, 25, 18, 0), "交表"),
    ("11月30日前交", datetime(2026, 11, 30, 18, 0), "交"),
    ("晚上8点前交作业", datetime(2026, 11, 24, 20, 0), "交作业"),
    ("今晚11点前收集身份证复印件", datetime(2026, 11, 24, 23, 0), "收集身份证复印件"),
]


@pytest.mark.parametrize("text,due,title", _C2_CASES)
def test_parse_and_title_table(text, due, title):
    parsed = _parse_when(text, _NOW_TUE, _TZ)
    assert parsed is not None, f"{text} 应被解析为时间"
    local = parsed.astimezone(ZoneInfo(_TZ))
    assert (local.year, local.month, local.day, local.hour, local.minute) == (
        due.year, due.month, due.day, due.hour, due.minute
    ), f"{text} 解析为 {local}，应为 {due}"
    assert _extract_title(text) == title, f"{text} 事项应为「{title}」"


def test_date_only_flag_and_card_note(two_classes, frozen_now):
    """C-3：只写日期时按 18:00，卡片注明（未写具体时间，按 18:00）。"""
    from apps.workflows.assistant_flow import confirmation_card

    draft = _start(two_classes, frozen_now)
    draft = choose_template(draft, "other", frozen_now)
    draft = handle_text(draft, "周五之前交报告", frozen_now)
    assert draft.status == AssistantDraft.STATUS_CONFIRMING, "事项与时间都有，应直接进入确认"
    assert draft.slots.get("date_only") is True
    card = confirmation_card(draft, frozen_now)
    assert "截止：11月27日 18:00（未写具体时间，按 18:00）" in card
    assert "事项：交报告" in card


def test_full_time_overrides_date_only_note(two_classes, frozen_now):
    """补写具体时间后，卡片不再显示按 18:00 的标注。"""
    from apps.workflows.assistant_flow import confirmation_card

    draft = _start(two_classes, frozen_now)
    draft = choose_template(draft, "other", frozen_now)
    draft = handle_text(draft, "周五之前交报告", frozen_now)
    draft = edit_field(draft, "due_at", frozen_now)
    draft = handle_text(draft, "11月27日 20:00", frozen_now)
    assert draft.status == AssistantDraft.STATUS_CONFIRMING
    card = confirmation_card(draft, frozen_now)
    assert "按 18:00" not in card
    assert "截止：11月27日 20:00" in card


_D13_CASES = [
    ("交社会实践登记表，12月10日 18:00截止", "交社会实践登记表"),
    ("作业周五18点截止", "作业"),
    ("明天截止交报名表", "交报名表"),
    ("报名截止到周五", "报名"),
]


@pytest.mark.parametrize("text,title", _D13_CASES)
def test_extract_title_strips_jiezhi(text, title):
    """D-13：紧挨时间的“截止/截止前/截止到”跟随时间一起去掉。"""
    assert _extract_title(text) == title, f"{text} 事项应为「{title}」"

def _team_setup(classroom, mode, team_specs):
    """建 active 长期小组方案：team_specs 为 (组名, [学号]) 列表。"""
    from apps.roster.models import Team, TeamMember, TeamPlan

    plan = TeamPlan.objects.create(
        classroom=classroom, title="长期小组", mode=mode, active=True
    )
    memberships = {
        m.student.student_no: m
        for m in Membership.objects.filter(classroom=classroom, active=True).select_related("student")
    }
    for sort, (name, nos) in enumerate(team_specs):
        team = Team.objects.create(plan=plan, name=name, sort=sort)
        for no in nos:
            TeamMember.objects.create(plan=plan, team=team, membership=memberships[no])
    return plan


def _confirming_draft_with_audience(two_classes, frozen_now, team_name=None):
    draft = _start(two_classes, frozen_now)
    draft = choose_template(draft, "other", frozen_now)
    draft = handle_text(draft, "小组讨论", frozen_now)
    draft = handle_text(draft, "11月26日 18:00", frozen_now)
    assert draft.status == AssistantDraft.STATUS_CONFIRMING
    if team_name is not None:
        draft = edit_field(draft, "audience", frozen_now)
        draft = handle_text(draft, team_name, frozen_now)
        assert draft.status == AssistantDraft.STATUS_CONFIRMING
    return draft


def test_publish_to_team_only_reaches_team_members(two_classes, frozen_now, django_user_model):
    """6A：按小组发送只有组内学生收到待办和私聊，卡片对象行带组内人数。"""
    plan = _team_setup(two_classes.class_a, "fixed", [
        ("第一组", ["S001", "S002"]),
        ("第二组", ["S003"]),
    ])
    zhang_user = django_user_model.objects.create_user("zhang_team", password="pw")
    zhang = Student.objects.get(student_no="S001")
    zhang.web_user = zhang_user
    zhang.save(update_fields=["web_user"])

    draft = _confirming_draft_with_audience(two_classes, frozen_now, "第一组")
    assert draft.slots["audience"] == "第一组"
    card = _last_assistant_text(draft)
    assert "对象：第一组 2 人" in card
    assert "没分组" not in card, "老师指定模式不提示没分组"

    result = confirm(draft, two_classes.user_a, now=frozen_now)
    notice = result.notice
    assert sorted(notice.assignment_set.values_list("student__student_no", flat=True)) == ["S001", "S002"]
    assert list(DirectMessage.objects.filter(notice=notice, kind="new").values_list("recipient_id", flat=True)) == [zhang_user.pk]
    revision = notice.noticerevision_set.get(revision=1)
    assert revision.team_plan_id == plan.pk
    assert {row["student_no"]: row["group_key"] for row in revision.audience_snapshot} == {
        "S001": "第一组", "S002": "第一组",
    }
    assert notice.assignment_set.get(student__student_no="S001").target_group_at_publish == "第一组"


def test_team_card_shows_unassigned_hint_and_classwide_hides(two_classes, frozen_now):
    """6A：自选方案有人没分组时按组卡片加提示行，发全班不出现。"""
    _team_setup(two_classes.class_a, "self", [("第一组", ["S001"])])

    draft = _confirming_draft_with_audience(two_classes, frozen_now, "第一组")
    card = _last_assistant_text(draft)
    assert "对象：第一组 1 人" in card
    assert "还有 6 人没分组，不会收到这条通知" in card

    draft = edit_field(draft, "audience", frozen_now)
    draft = handle_text(draft, "全班", frozen_now)
    assert draft.slots.get("audience") == "class"
    card = _last_assistant_text(draft)
    assert "对象：全班 7 人" in card
    assert "没分组" not in card, "发全班时不应出现没分组提示"


def test_forged_team_name_is_rejected(two_classes, frozen_now):
    """6A：回答“发给谁？”时伪造不存在的小组名不写入 slots，重给选项。"""
    _team_setup(two_classes.class_a, "fixed", [("第一组", ["S001"])])

    draft = _confirming_draft_with_audience(two_classes, frozen_now)
    draft = edit_field(draft, "audience", frozen_now)
    assert draft.asking == "audience"
    assert _last_choices(draft) == ["全班", "第一组"]
    draft = handle_text(draft, "不存在的组", frozen_now)
    assert draft.asking == "audience"
    assert draft.slots.get("audience") is None
    assert "请点下面的选项选择发送对象" in _last_assistant_text(draft)
    assert _last_choices(draft) == ["全班", "第一组"]


def test_confirm_rejects_team_after_plan_closed(two_classes, frozen_now):
    """6A：方案在卡片生成后被结束，确认时不发布并退回追问对象。"""
    from apps.notices.models import Notice

    plan = _team_setup(two_classes.class_a, "fixed", [("第一组", ["S001"])])
    draft = _confirming_draft_with_audience(two_classes, frozen_now, "第一组")

    plan.active = False
    plan.save(update_fields=["active"])
    with pytest.raises(FlowError) as exc:
        confirm(draft, two_classes.user_a, now=frozen_now)
    assert exc.value.code == "INVALID_AUDIENCE"
    assert exc.value.message == "这个小组已经不存在，请重新选择对象"
    assert Notice.objects.count() == 0
    draft.refresh_from_db()
    assert draft.status == AssistantDraft.STATUS_COLLECTING
    assert draft.asking == "audience"
    assert draft.slots.get("audience") is None
    assert _last_choices(draft) == ["全班"], "方案结束后退回追问只剩全班可选"

def _confirming_other_draft(two_classes, frozen_now):
    draft = _start(two_classes, frozen_now)
    draft = choose_template(draft, "other", frozen_now)
    draft = handle_text(draft, "小组讨论", frozen_now)
    draft = handle_text(draft, "11月26日 18:00", frozen_now)
    assert draft.status == AssistantDraft.STATUS_CONFIRMING
    return draft


def test_team_setup_no_team_option(two_classes, frozen_now):
    """6B：不组队是默认，卡片无组队行，Notice.team_plan 为空。"""
    from apps.notices.models import Notice

    draft = _confirming_other_draft(two_classes, frozen_now)
    draft = edit_field(draft, "team_setup", frozen_now)
    assert draft.asking == "team_setup"
    assert _last_choices(draft) == ["不组队", "临时组队"], "没有长期方案时不出现“用长期小组”"
    draft = handle_text(draft, "不组队", frozen_now)
    assert draft.status == AssistantDraft.STATUS_CONFIRMING
    assert "组队：" not in _last_assistant_text(draft)
    confirm(draft, two_classes.user_a, now=frozen_now)
    notice = Notice.objects.get()
    assert notice.team_plan_id is None


def test_team_setup_use_long_term_plan(two_classes, frozen_now):
    """6B：用长期小组——选项出现、卡片显示方案名、Notice.team_plan 指向长期方案。"""
    from apps.notices.models import Notice

    plan = _team_setup(two_classes.class_a, "fixed", [("第一组", ["S001"])])
    draft = _confirming_other_draft(two_classes, frozen_now)
    draft = edit_field(draft, "team_setup", frozen_now)
    assert _last_choices(draft) == ["不组队", "用长期小组", "临时组队"]
    draft = handle_text(draft, "用长期小组", frozen_now)
    assert draft.status == AssistantDraft.STATUS_CONFIRMING
    assert "组队：用长期小组「长期小组」" in _last_assistant_text(draft)
    confirm(draft, two_classes.user_a, now=frozen_now)
    notice = Notice.objects.get()
    assert notice.team_plan_id == plan.pk


def test_temp_team_question_order_and_card_line(two_classes, frozen_now):
    """6B：临时组队依次追问方式→每组几人→（自选）截止时间；卡片显示组队行。"""
    draft = _confirming_other_draft(two_classes, frozen_now)
    draft = edit_field(draft, "team_setup", frozen_now)
    draft = handle_text(draft, "临时组队", frozen_now)
    assert draft.asking == "team_mode"
    assert _last_choices(draft) == ["学生自选", "系统随机"]

    draft = handle_text(draft, "学生自选", frozen_now)
    assert draft.asking == "team_size"
    assert _last_choices(draft) == ["2 人", "3 人", "4 人", "5 人"]

    draft = handle_text(draft, "4 人", frozen_now)
    assert draft.asking == "team_deadline", "学生自选要问组队截止时间"

    draft = handle_text(draft, "11月25日 18:00", frozen_now)
    assert draft.status == AssistantDraft.STATUS_CONFIRMING
    card = _last_assistant_text(draft)
    assert "组队：临时组队，学生自选，每组 4 人，11月25日 18:00 前选好" in card


def test_temp_team_random_skips_deadline(two_classes, frozen_now):
    """6B：系统随机不问组队截止时间，发布后当场补齐、人人都有组。"""
    from apps.roster.models import Membership, TeamMember

    draft = _confirming_other_draft(two_classes, frozen_now)
    draft = edit_field(draft, "team_setup", frozen_now)
    draft = handle_text(draft, "临时组队", frozen_now)
    draft = handle_text(draft, "系统随机", frozen_now)
    draft = handle_text(draft, "4 人", frozen_now)
    assert draft.status == AssistantDraft.STATUS_CONFIRMING, "系统随机不问截止时间"
    assert "组队：临时组队，系统随机，每组 4 人" in _last_assistant_text(draft)
    assert "前选好" not in _last_assistant_text(draft)

    confirm(draft, two_classes.user_a, now=frozen_now)
    draft.refresh_from_db()
    notice = draft.notice
    plan = notice.team_plan
    assert plan.scope == "notice"
    assert (plan.mode, plan.team_size) == ("random", 4)
    assert plan.title == "小组讨论", "临时方案 title 用通知的事项"
    member_count = Membership.objects.filter(classroom=two_classes.class_a, active=True).count()
    assert TeamMember.objects.filter(plan=plan).count() == member_count, "发布后人人都有组"
    counts = [TeamMember.objects.filter(team=t).count() for t in plan.team_set.all()]
    assert max(counts) - min(counts) <= 1


def test_temp_team_deadline_must_be_before_notice_due(two_classes, frozen_now):
    """6B REQ-E-03：组队截止时间不早于通知截止时间时被拒绝并重新追问。"""
    draft = _confirming_other_draft(two_classes, frozen_now)
    draft = edit_field(draft, "team_setup", frozen_now)
    draft = handle_text(draft, "临时组队", frozen_now)
    draft = handle_text(draft, "学生自选", frozen_now)
    draft = handle_text(draft, "4 人", frozen_now)
    assert draft.asking == "team_deadline"

    draft = handle_text(draft, "11月27日 18:00", frozen_now)
    assert draft.asking == "team_deadline", "晚于通知截止（11月26日）应重新追问"
    assert "组队截止时间要早于通知的截止时间" in _last_assistant_text(draft)
    assert draft.slots.get("team_deadline") is None

    draft = handle_text(draft, "11月25日 18:00", frozen_now)
    assert draft.status == AssistantDraft.STATUS_CONFIRMING
    assert draft.slots["team_deadline"].startswith("2026-11-25")


def test_temp_team_size_accepts_text_between_2_and_10(two_classes, frozen_now):
    """6B：每组几人也接受“N人”文字，范围 2～10，超范围重新追问。"""
    draft = _confirming_other_draft(two_classes, frozen_now)
    draft = edit_field(draft, "team_setup", frozen_now)
    draft = handle_text(draft, "临时组队", frozen_now)
    draft = handle_text(draft, "系统随机", frozen_now)
    draft = handle_text(draft, "6人", frozen_now)
    assert draft.status == AssistantDraft.STATUS_CONFIRMING, "“6人”应被接受"
    assert draft.slots["team_size"] == 6

    draft = edit_field(draft, "team_setup", frozen_now)
    draft = handle_text(draft, "临时组队", frozen_now)
    draft = handle_text(draft, "系统随机", frozen_now)
    draft = handle_text(draft, "11 人", frozen_now)
    assert draft.asking == "team_size", "超过 10 应重新追问"
    assert "每组人数请写 2 至 10 人" in _last_assistant_text(draft)


def test_duplicate_check_compares_audience(two_classes, frozen_now):
    """6B E-8：给不同小组发同名同时间的通知不误报重复；同组重复仍要报。"""
    from apps.notices.models import Notice

    _team_setup(two_classes.class_a, "fixed", [("第一组", ["S001"]), ("第二组", ["S002"])])

    first = _confirming_draft_with_audience(two_classes, frozen_now, "第一组")
    confirm(first, two_classes.user_a, now=frozen_now)
    assert Notice.objects.count() == 1

    second = _confirming_draft_with_audience(two_classes, frozen_now, "第二组")
    card = _last_assistant_text(second)
    assert "已有相同通知" not in card, "E-8：第二组与第一组对象不同，不应误报重复"
    confirm(second, two_classes.user_a, now=frozen_now)
    assert Notice.objects.count() == 2, "第二组应正常发布"

    third = _confirming_draft_with_audience(two_classes, frozen_now, "第一组")
    card = _last_assistant_text(third)
    assert "已有相同通知" in card, "同组同名同时间的通知仍应报重复"
    assert third.slots.get("dup_warned"), "卡片生成时已记录重复短码"

    classwide = _confirming_draft_with_audience(two_classes, frozen_now, "全班")
    card = _last_assistant_text(classwide)
    assert "已有相同通知" not in card, "发全班与发小组对象不同，不应误报重复"

def _draft_with_temp_team(two_classes, frozen_now, team_name=None):
    """构造确认状态、且已选临时组队（系统随机）的草稿。"""
    draft = _confirming_draft_with_audience(two_classes, frozen_now, team_name)
    draft.slots["team_setup"] = "temp"
    draft.slots["team_mode"] = "random"
    draft.slots["team_size"] = 3
    draft.save(update_fields=["slots", "updated_at"])
    return draft


def test_team_setup_choices_hide_temp_for_group_audience(two_classes, frozen_now):
    """F-3：发送对象是某个小组时，组队选项里不出现“临时组队”。"""
    _team_setup(two_classes.class_a, "fixed", [("第一组", ["S001"]), ("第二组", ["S002"])])
    draft = _confirming_draft_with_audience(two_classes, frozen_now, "第一组")

    draft = edit_field(draft, "team_setup", frozen_now)
    assert draft.asking == "team_setup"
    assert _last_choices(draft) == ["不组队", "用长期小组"], "发小组时不应出现“临时组队”"


def test_confirm_rejects_temp_team_for_group_audience(two_classes, frozen_now):
    """F-3：confirm 遇到“发小组+临时组队”组合时拒绝发布、不建临时方案。"""
    from apps.notices.models import Notice
    from apps.roster.models import TeamPlan

    _team_setup(two_classes.class_a, "fixed", [("第一组", ["S001"])])
    draft = _draft_with_temp_team(two_classes, frozen_now, "第一组")

    with pytest.raises(FlowError) as exc:
        confirm(draft, two_classes.user_a, now=frozen_now)
    assert exc.value.code == "TEAM_AUDIENCE_CONFLICT"
    assert "不能临时组队" in exc.value.message
    assert Notice.objects.count() == 0
    assert not TeamPlan.objects.filter(scope="notice").exists(), "F-4 兜底：不得留下孤儿方案"
    draft.refresh_from_db()
    assert draft.status == AssistantDraft.STATUS_COLLECTING
    assert draft.asking == "team_setup", "退回重新设置组队"
    assert draft.slots.get("team_setup") is None


def test_confirm_stale_audience_leaves_no_temp_plan(two_classes, frozen_now):
    """F-4：对象小组已失效时不发布，也不再留下已建好的临时方案。"""
    from apps.notices.models import Notice
    from apps.roster.models import TeamPlan

    plan = _team_setup(two_classes.class_a, "fixed", [("第一组", ["S001"])])
    draft = _draft_with_temp_team(two_classes, frozen_now, "第一组")

    plan.active = False
    plan.save(update_fields=["active"])
    with pytest.raises(FlowError) as exc:
        confirm(draft, two_classes.user_a, now=frozen_now)
    assert exc.value.code == "INVALID_AUDIENCE"
    assert Notice.objects.count() == 0
    assert not TeamPlan.objects.filter(scope="notice").exists(), "F-4：先检查后建方案，不留孤儿"
    draft.refresh_from_db()
    assert draft.asking == "audience", "退回追问发送对象"


def test_confirm_rejects_team_deadline_after_notice_due(two_classes, frozen_now):
    """F-5：通知截止时间被改到组队截止时间之前时，confirm 拦下并退回追问。"""
    from datetime import timedelta

    from apps.notices.models import Notice

    draft = _confirming_draft_with_audience(two_classes, frozen_now)
    due = datetime.fromisoformat(draft.slots["due_at"])
    draft.slots["team_setup"] = "temp"
    draft.slots["team_mode"] = "self"
    draft.slots["team_size"] = 4
    draft.slots["team_deadline"] = (due + timedelta(days=1)).isoformat()
    draft.save(update_fields=["slots", "updated_at"])

    with pytest.raises(FlowError) as exc:
        confirm(draft, two_classes.user_a, now=frozen_now)
    assert exc.value.code == "STALE_TEAM_DEADLINE"
    assert "组队截止时间要早于通知" in exc.value.message
    assert Notice.objects.count() == 0
    draft.refresh_from_db()
    assert draft.asking == "team_deadline", "退回重新追问组队截止时间"
    assert draft.slots.get("team_deadline") is None

    draft = handle_text(draft, "11月25日 18:00", frozen_now)
    assert draft.status == AssistantDraft.STATUS_CONFIRMING
    confirm(draft, two_classes.user_a, now=frozen_now)
    assert Notice.objects.count() == 1
    notice = Notice.objects.get()
    assert notice.team_plan.scope == "notice"
    assert notice.team_plan.join_deadline == datetime.fromisoformat(
        draft.slots["team_deadline"]
    ), "重新回答后按新的组队截止时间建方案"
