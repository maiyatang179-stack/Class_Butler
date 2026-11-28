"""第 15 批：深度思考下的班务对话、AI 判断通知类型，以及通知的统一格式。

- 粘贴的长通知：标题取一句短话，原文排版后存为正文，群卡片/私信/详情折叠显示；
- 深度思考开启：不是通知的话由 AI 回复；待确认时可以回答问题或按原话改草稿；
- AI 给出的通知类型、链接直接用上；
- 修订通知时补充信息（地点、正文等）不丢。
全部 mock 模型，不访问网络。
"""

import uuid
from datetime import UTC, datetime

import pytest
from django.urls import reverse

from apps.chat.models import AssistantDraft, DirectMessage
from apps.interpretation.schemas import ChatResult, DraftEdits, ExtractResult, PublishItem
from apps.notices.models import Notice, NoticeRevision
from apps.roster.models import Membership, Student
from apps.workflows.assistant_flow import _recent_notices
from apps.workflows.notice_format import is_long_text, normalize_body, short_title
from apps.workflows.revise_notice import revise_notice

pytestmark = pytest.mark.django_db

_NOW = datetime(2026, 11, 24, 9, 0, tzinfo=UTC)

LONG = (
    "通知:\r\n        各位同学，大家好！\r\n       本学期读书报告的提交安排如下：\r\n\r\n\r\n"
    "       1️⃣字数不少于1500字；\r\n       2️⃣请于12月1日18:00前提交到学习通。\r\n"
    "        收到无需回复，谢谢"
)
LONG_BODY = (
    "通知:\n各位同学，大家好！\n本学期读书报告的提交安排如下：\n\n"
    "1️⃣字数不少于1500字；\n2️⃣请于12月1日18:00前提交到学习通。\n收到无需回复，谢谢"
)
LONG_TITLE = "本学期读书报告的提交安排如下"


@pytest.fixture
def frozen(monkeypatch):
    import django.utils.timezone as djtz

    monkeypatch.setattr(djtz, "now", lambda: _NOW)
    return _NOW


@pytest.fixture
def student_user(two_classes, django_user_model):
    user = django_user_model.objects.create_user("stu_fmt", password="pw")
    student = Student.objects.create(student_no="S300", name="格式学生", web_user=user)
    Membership.objects.create(classroom=two_classes.class_a, student=student)
    return user


def _post(client, **data):
    data["request_id"] = str(uuid.uuid4())
    return client.post("/assistant/", data)


def _fake(monkeypatch, extract=None, chat=None):
    class _Fake:
        def __init__(self):
            self.chat_requests = []
            self.extract_requests = []

        def extract(self, request):
            self.extract_requests.append(request)
            if extract is None:
                return ExtractResult(intent="unknown", questions=["请补充"])
            return extract(request)

        def chat(self, request):
            self.chat_requests.append(request)
            return chat(request) if chat else None

    fake = _Fake()
    monkeypatch.setattr("apps.interpretation.providers.http_model.get_provider", lambda: fake)
    return fake


def _latest_draft(user):
    return AssistantDraft.objects.filter(user=user).order_by("-pk").first()


# ---------- 纯函数 ----------

def test_normalize_body_tidies_pasted_notice():
    assert normalize_body(LONG) == LONG_BODY
    assert is_long_text(LONG)
    assert not is_long_text("周五18点前交实训报告")


@pytest.mark.parametrize("text, title", [
    (LONG, LONG_TITLE),
    ("2026年\"世界艾滋病日\"宣传教育活动通知\n各位心理委员：\n现将通知转发", "2026年\"世界艾滋病日\"宣传教育活动通知"),
    ("@所有人 明天下午班会请准时参加，地点J3-223，不得请假，迟到的同学要写检讨书交给班长", None),
])
def test_short_title(text, title):
    result = short_title(text)
    assert len(result) <= 30
    if title is None:  # 太长的一句截断加省略号，并去掉“@所有人”
        assert result.startswith("明天下午班会请准时参加") and result.endswith("…")
    else:
        assert result == title


# ---------- 规则识别（深度思考关闭）也要排版 ----------

def test_long_notice_rules_only_short_title_and_body(client, two_classes, frozen, student_user):
    client.force_login(two_classes.user_a)
    _post(client, action="thinking", value="off")
    _post(client, action="text", text=LONG)
    draft = _latest_draft(two_classes.user_a)
    assert draft.status == AssistantDraft.STATUS_CONFIRMING
    assert draft.slots["title"] == LONG_TITLE
    assert draft.slots["body"] == LONG_BODY
    card = draft.turns.filter(kind="card").last().text
    assert f"事项：{LONG_TITLE}" in card
    assert f"全文：已附原文（{len(LONG_BODY)} 字）" in card

    _post(client, action="confirm")
    revision = NoticeRevision.objects.get(notice__classroom=two_classes.class_a)
    assert revision.title == LONG_TITLE
    assert revision.details["body"] == LONG_BODY

    feed = client.get(reverse("class-chat", args=[two_classes.class_a.pk])).content.decode()
    assert "查看全文" in feed and 'class="notice-body"' in feed
    assert "1️⃣字数不少于1500字；" in feed

    message = DirectMessage.objects.filter(recipient=student_user, kind="new").get()
    lines = message.text.split("\n")
    assert lines[0].endswith(LONG_TITLE) and lines[1] == "截止：12月01日 18:00".replace("12月01日", "12月1日")
    assert "1500" not in message.text, "私信正文只放摘要，全文折叠在私信页"

    client.force_login(student_user)
    inbox = client.get(reverse("assistant-inbox")).content.decode()
    assert "查看全文" in inbox and "1️⃣字数不少于1500字；" in inbox
    tasks = client.get(reverse("my-tasks")).content.decode()
    assert LONG_TITLE in tasks


def test_dm_text_keeps_line_breaks_in_css():
    from pathlib import Path

    css = (Path(__file__).resolve().parents[2] / "apps/console/templates/console/chat.css").read_text(encoding="utf-8")
    assert ".dm-card .dm-text{margin:0 0 10px;white-space:pre-line}" in css
    assert ".notice-body{white-space:pre-line" in css


# ---------- 深度思考：班务对话 ----------

def test_chat_reply_for_non_notice(client, two_classes, frozen, monkeypatch):
    fake = _fake(monkeypatch, extract=lambda r: ExtractResult(
        intent="chat", reply="你好！我是班务助手，可以帮你发通知。\n直接把通知内容发给我就行。"))
    client.force_login(two_classes.user_a)
    _post(client, action="text", text="你好，你能做什么？")
    draft = _latest_draft(two_classes.user_a)
    last = draft.turns.order_by("-id").first()
    assert last.text.startswith("你好！我是班务助手")
    assert draft.template == "" and draft.slots == {}, "不应当成通知"
    assert Notice.objects.count() == 0
    assert fake.extract_requests[0].recent_notices == []
    page = client.get("/assistant/").content.decode()
    assert "直接把通知内容发给我就行" in page


def _to_confirming(client, two_classes, text="12月1日18:00前交实训报告"):
    client.force_login(two_classes.user_a)
    _post(client, action="text", text=text)
    draft = _latest_draft(two_classes.user_a)
    assert draft.status == AssistantDraft.STATUS_CONFIRMING
    return draft


def test_confirming_question_gets_ai_answer(client, two_classes, frozen, monkeypatch):
    fake = _fake(monkeypatch, chat=lambda r: ChatResult(reply="同学们会收到私信和群通知。"))
    draft = _to_confirming(client, two_classes)
    _post(client, action="text", text="学生会收到什么？")
    draft.refresh_from_db()
    assert draft.turns.order_by("-id").first().text == "同学们会收到私信和群通知。"
    assert draft.status == AssistantDraft.STATUS_CONFIRMING
    request = fake.chat_requests[0]
    assert "事项：交实训报告" in request.draft_card
    assert request.text == "学生会收到什么？"


def test_confirming_edit_by_sentence(client, two_classes, frozen, monkeypatch):
    new_due = datetime(2026, 12, 5, 9, 0, tzinfo=UTC)
    _fake(monkeypatch, chat=lambda r: ChatResult(
        reply="已改好，请核对。", edits=DraftEdits(location="J3-223", due_at=new_due, title="提交实训报告")))
    draft = _to_confirming(client, two_classes)
    _post(client, action="text", text="地点写J3-223，时间改到12月5日下午5点，标题叫提交实训报告")
    draft.refresh_from_db()
    assert draft.slots["location"] == "J3-223"
    assert draft.slots["title"] == "提交实训报告"
    assert datetime.fromisoformat(draft.slots["due_at"]) == new_due
    texts = list(draft.turns.order_by("-id").values_list("text", flat=True)[:2])
    assert "地点：J3-223" in texts[0] and "12月5日 17:00" in texts[0], "修改后重新出确认卡片"
    assert texts[1] == "已改好，请核对。"

    _post(client, action="confirm")
    revision = NoticeRevision.objects.get(notice__classroom=two_classes.class_a)
    assert revision.title == "提交实训报告" and revision.details["location"] == "J3-223"


def test_confirming_edit_rejects_invented_values(client, two_classes, frozen, monkeypatch):
    _fake(monkeypatch, chat=lambda r: ChatResult(
        reply="好的。", edits=DraftEdits(location="火星基地", due_at=datetime(2026, 11, 1, tzinfo=UTC))))
    draft = _to_confirming(client, two_classes)
    before = dict(draft.slots)
    _post(client, action="text", text="地点改一下")
    draft.refresh_from_db()
    assert "location" not in draft.slots, "地点不是老师原话里的字，不采用"
    assert draft.slots["due_at"] == before["due_at"], "过去的时间不采用"
    assert draft.turns.order_by("-id").first().text == "好的。"


def test_confirming_without_ai_keeps_guide(client, two_classes, frozen, monkeypatch):
    _fake(monkeypatch, chat=lambda r: None)
    draft = _to_confirming(client, two_classes)
    _post(client, action="text", text="你好")
    assert draft.turns.order_by("-id").first().text.startswith("必填项已齐")


def test_thinking_off_never_calls_chat(client, two_classes, frozen, monkeypatch):
    fake = _fake(monkeypatch, chat=lambda r: ChatResult(reply="不应出现"))
    client.force_login(two_classes.user_a)
    _post(client, action="thinking", value="off")
    _to_confirming(client, two_classes)
    _post(client, action="text", text="你好")
    assert fake.chat_requests == [] and fake.extract_requests == []


# ---------- 深度思考：AI 判断通知类型 ----------

def test_ai_template_and_link_used(client, two_classes, frozen, monkeypatch):
    text = "消防安全知识竞赛，12月1日18:00前填写 https://example.com/f 完成作答"
    _fake(monkeypatch, extract=lambda r: ExtractResult(intent="publish", items=[PublishItem(
        title="完成消防安全知识竞赛", audience_type="class", audience_label="",
        due_at=datetime(2026, 12, 1, 10, 0, tzinfo=UTC), evidence="消防安全知识竞赛",
        template="signup", link="https://example.com/f",
    )]))
    client.force_login(two_classes.user_a)
    _post(client, action="text", text=text)
    draft = _latest_draft(two_classes.user_a)
    assert draft.template == "signup"
    assert draft.slots["link"] == "https://example.com/f"
    assert draft.status == AssistantDraft.STATUS_CONFIRMING, "AI 给了链接就不用再追问"


def test_ai_invalid_template_or_invented_link_ignored(client, two_classes, frozen, monkeypatch):
    text = "12月1日18:00前交实训报告"
    _fake(monkeypatch, extract=lambda r: ExtractResult(intent="publish", items=[PublishItem(
        title="提交实训报告", audience_type="class", audience_label="",
        due_at=datetime(2026, 12, 1, 10, 0, tzinfo=UTC), evidence="交实训报告",
        template="party", link="https://evil.example.com",
    )]))
    client.force_login(two_classes.user_a)
    _post(client, action="text", text=text)
    draft = _latest_draft(two_classes.user_a)
    assert draft.template == "homework"
    assert "link" not in draft.slots


def test_long_notice_ai_title_and_due_win(client, two_classes, frozen, monkeypatch):
    """长通知里先写活动时间、后写报名截止：以 AI 的短标题和截止时间为准，原文仍完整保存。"""
    text = "讲座通知\n活动时间：12月3日15:00\n地点：图书馆8楼报告厅\n请于12月1日18:00前提交报告"
    _fake(monkeypatch, extract=lambda r: ExtractResult(intent="publish", items=[PublishItem(
        title="提交讲座报告", audience_type="class", audience_label="",
        due_at=datetime(2026, 12, 1, 10, 0, tzinfo=UTC), evidence="请于12月1日18:00前提交报告",
        template="homework",
    )]))
    client.force_login(two_classes.user_a)
    _post(client, action="text", text=text)
    draft = _latest_draft(two_classes.user_a)
    assert draft.slots["title"] == "提交讲座报告"
    assert datetime.fromisoformat(draft.slots["due_at"]) == datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    assert draft.slots["body"] == text


def test_recent_notices_have_no_student_names(client, two_classes, frozen):
    client.force_login(two_classes.user_a)
    _post(client, action="thinking", value="off")
    _post(client, action="text", text="12月1日18:00前交实训报告")
    _post(client, action="confirm")
    rows = _recent_notices(two_classes.class_a, _NOW)
    assert len(rows) == 1
    assert set(rows[0]) == {"code", "title", "time", "done", "total"}
    assert rows[0]["total"] > 0 and rows[0]["done"] == 0


# ---------- 修订不丢补充信息 ----------

def test_revise_keeps_details(client, two_classes, frozen):
    client.force_login(two_classes.user_a)
    _post(client, action="thinking", value="off")
    _post(client, action="text", text=LONG)
    _post(client, action="confirm")
    notice = Notice.objects.get(classroom=two_classes.class_a)
    revise_notice(notice_id=notice.pk, actor="owner_a", actor_user=two_classes.user_a, expected_revision=1,
                  changes={"due_at": datetime(2026, 12, 2, 10, 0, tzinfo=UTC)})
    latest = NoticeRevision.objects.get(notice=notice, revision=2)
    assert latest.details["body"] == LONG_BODY
    detail = client.get(reverse("console-notice-detail", args=[two_classes.class_a.pk, notice.short_code]))
    html = detail.content.decode()
    assert "查看全文" in html and "截止：12月02日 18:00" in html


# ---------- 自审修复 ----------

def test_naive_due_edit_uses_class_timezone(client, two_classes, frozen, monkeypatch):
    """模型给的时间没带时区：按班级时区理解，不报 500。"""
    _fake(monkeypatch, chat=lambda r: ChatResult(
        reply="已改好。", edits=DraftEdits(due_at=datetime(2026, 12, 5, 17, 0))))
    draft = _to_confirming(client, two_classes)
    response = _post(client, action="text", text="时间改到12月5日下午5点")
    assert response.status_code == 302
    draft.refresh_from_db()
    assert datetime.fromisoformat(draft.slots["due_at"]) == datetime(2026, 12, 5, 9, 0, tzinfo=UTC)


def test_title_edit_only_when_asked(client, two_classes, frozen, monkeypatch):
    _fake(monkeypatch, chat=lambda r: ChatResult(reply="发给全班。", edits=DraftEdits(title="别的标题")))
    draft = _to_confirming(client, two_classes)
    _post(client, action="text", text="这条会发给谁？")
    draft.refresh_from_db()
    assert draft.slots["title"] == "交实训报告", "老师没提标题，不改"


def test_medium_single_line_keeps_rule_title(client, two_classes, frozen):
    text = "请全班同学于12月1日18:00前提交实训报告到学习通平台，逾期不予受理，有问题联系学委，谢谢大家配合"
    client.force_login(two_classes.user_a)
    _post(client, action="thinking", value="off")
    _post(client, action="text", text=text)
    draft = _latest_draft(two_classes.user_a)
    assert "12月1日" not in draft.slots["title"] and len(draft.slots["title"]) <= 30
    assert "body" not in draft.slots


def test_short_title_keeps_remind_verb():
    assert short_title("提醒大家周五前交班费\n金额50元，交给生活委员，逾期不候哦同学们注意") == "提醒大家周五前交班费"
    assert short_title("提醒：\n周五前交班费\n金额50元，交给生活委员，逾期不候") == "周五前交班费"


def test_thinking_hint_shown_on_confirm_card(client, two_classes, frozen, monkeypatch):
    monkeypatch.setattr("apps.console.assistant_window.ai_available", lambda: True)
    _fake(monkeypatch)
    _to_confirming(client, two_classes)
    assert 'id="thinking-wait"' in client.get("/assistant/").content.decode()
