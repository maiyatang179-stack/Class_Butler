"""第 14 批：深度思考排查发现的问题。

D-1 多事项逐件发布时，网页上点“继续下一项/不用了”要交给已发布的那份草稿；
D-2 发给模型的发送时间要换成班级本地时间，凌晨也不能把“明天”算早一天；
D-3 深度思考开启且 AI 可用时，助手页有“正在深度思考”等待提示。
全部走页面 POST（Django 测试客户端），并 mock 模型，不访问网络。
"""

import json
import uuid
from datetime import UTC, datetime

import httpx
import pytest

from apps.chat.models import AssistantDraft
from apps.interpretation.providers.http_model import HttpModelProvider
from apps.interpretation.schemas import ExtractRequest, ExtractResult, PublishItem
from apps.notices.models import Notice, NoticeRevision

pytestmark = pytest.mark.django_db

_NOW = datetime(2026, 11, 24, 9, 0, tzinfo=UTC)


@pytest.fixture
def frozen_now(monkeypatch):
    import django.utils.timezone as djtz

    monkeypatch.setattr(djtz, "now", lambda: _NOW)
    return _NOW


def _item(title, due, evidence):
    return PublishItem(
        title=title, audience_type="class", audience_label="",
        due_at=datetime.fromisoformat(due), remind_before_minutes=None,
        submission_method=None, location=None, evidence=evidence,
    )


@pytest.fixture
def two_item_model(monkeypatch):
    class _Fake:
        def extract(self, request):
            return ExtractResult(intent="publish", questions=[], items=[
                _item("交实训报告", "2026-12-04T18:00:00+08:00", "交实训报告"),
                _item("交登记表", "2026-12-04T18:00:00+08:00", "登记表"),
            ])

    monkeypatch.setattr("apps.interpretation.providers.http_model.get_provider", lambda: _Fake())


def _post(client, **data):
    data["request_id"] = str(uuid.uuid4())
    return client.post("/assistant/", data)


def _start_two_items(client):
    _post(client, action="text", text="交实训报告和登记表，周五18点截止")
    _post(client, action="confirm")


def test_continue_next_item_through_web_publishes_both(client, two_classes, frozen_now, two_item_model):
    client.force_login(two_classes.user_a)
    _start_two_items(client)
    published = AssistantDraft.objects.filter(user=two_classes.user_a).order_by("-pk").first()
    assert published.status == AssistantDraft.STATUS_PUBLISHED
    assert len(published.queue) == 1

    _post(client, action="choice", value="继续下一项")
    second = AssistantDraft.objects.filter(user=two_classes.user_a).order_by("-pk").first()
    assert second.pk != published.pk
    assert second.slots["title"] == "交登记表"
    assert second.status == AssistantDraft.STATUS_CONFIRMING
    assert "这个选项已过期" not in "".join(second.turns.values_list("text", flat=True))

    _post(client, action="confirm")
    titles = sorted(NoticeRevision.objects.filter(notice__classroom=two_classes.class_a)
                    .values_list("title", flat=True))
    assert titles == ["交实训报告", "交登记表"]
    assert Notice.objects.filter(classroom=two_classes.class_a).count() == 2


def test_stop_remaining_items_through_web(client, two_classes, frozen_now, two_item_model):
    client.force_login(two_classes.user_a)
    _start_two_items(client)
    before = AssistantDraft.objects.filter(user=two_classes.user_a).count()

    _post(client, action="choice", value="不用了")
    published = AssistantDraft.objects.filter(user=two_classes.user_a).order_by("-pk").first()
    assert AssistantDraft.objects.filter(user=two_classes.user_a).count() == before, "不应新建空草稿"
    assert published.queue == []
    assert published.turns.order_by("-id").first().text == "好的，剩下的不发了。"
    assert Notice.objects.filter(classroom=two_classes.class_a).count() == 1


def test_stale_choice_after_stop_is_rejected(client, two_classes, frozen_now, two_item_model):
    client.force_login(two_classes.user_a)
    _start_two_items(client)
    _post(client, action="choice", value="不用了")
    _post(client, action="choice", value="继续下一项")
    assert Notice.objects.filter(classroom=two_classes.class_a).count() == 1


def _capture_payload(monkeypatch):
    sent = {}

    def fake_post(url, json=None, headers=None, timeout=None):  # noqa: A002
        sent["payload"] = json
        return httpx.Response(500, request=httpx.Request("POST", url))

    monkeypatch.setattr("apps.interpretation.providers.http_model.httpx.post", fake_post)
    return sent


@pytest.mark.parametrize("utc_now, local_date, weekday", [
    (datetime(2026, 11, 28, 16, 30, tzinfo=UTC), "2026-11-29T00:30", "星期日"),  # 北京时间凌晨
    (datetime(2026, 11, 29, 2, 0, tzinfo=UTC), "2026-11-29T10:00", "星期日"),
])
def test_model_receives_local_send_time(monkeypatch, utc_now, local_date, weekday):
    sent = _capture_payload(monkeypatch)
    provider = HttpModelProvider("https://models.example.com/v1", "m", "k", 5, prompt="p", structured=False)
    provider.extract(ExtractRequest(text="明天下午3点集合", sent_at=utc_now, timezone="Asia/Shanghai"))
    content = json.loads(sent["payload"]["messages"][1]["content"])
    assert content["sent_at"].startswith(local_date)
    assert content["sent_at"].endswith("+08:00")
    assert content["weekday"] == weekday


def test_model_send_time_bad_timezone_falls_back(monkeypatch):
    sent = _capture_payload(monkeypatch)
    provider = HttpModelProvider("https://models.example.com/v1", "m", "k", 5, prompt="p", structured=False)
    when = datetime(2026, 11, 28, 16, 30, tzinfo=UTC)
    provider.extract(ExtractRequest(text="明天集合", sent_at=when, timezone="Not/AZone"))
    content = json.loads(sent["payload"]["messages"][1]["content"])
    assert content["sent_at"] == when.isoformat(), "时区名无效时原样发送，不报错"


def test_thinking_wait_hint_only_when_ai_ready_and_on(client, two_classes, monkeypatch):
    client.force_login(two_classes.user_a)
    monkeypatch.setattr("apps.console.assistant_window.ai_available", lambda: True)
    html = client.get("/assistant/").content.decode()
    assert 'id="thinking-wait"' in html and "正在深度思考" in html
    assert 'role="status" hidden' in html, "默认隐藏，发送时才显示"

    _post(client, action="thinking", value="off")
    assert 'id="thinking-wait"' not in client.get("/assistant/").content.decode()

    _post(client, action="thinking", value="on")
    monkeypatch.setattr("apps.console.assistant_window.ai_available", lambda: False)
    assert 'id="thinking-wait"' not in client.get("/assistant/").content.decode()


def test_thinking_wait_hint_hidden_when_ai_not_called(client, two_classes, monkeypatch):
    """已选模板或正在追问时不会调用 AI，不应显示深度思考等待提示。"""
    client.force_login(two_classes.user_a)
    monkeypatch.setattr("apps.console.assistant_window.ai_available", lambda: True)
    _post(client, action="template", key="homework")
    assert 'id="thinking-wait"' not in client.get("/assistant/").content.decode()
