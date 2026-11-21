"""T4-09：AI 与网站集成验收——AC-4 匹配冲突、AC-7 日期歧义、更换模型、API Key 失效降级。"""

import uuid
from datetime import UTC

import pytest

pytestmark = pytest.mark.django_db


def group_event(bot, room="room_a", sender="teacher_03", msg_id="g1", text=""):
    return {
        "schema_version": 1,
        "event_id": str(uuid.uuid4()),
        "bot_key": bot.bot_key,
        "source_message_id": msg_id,
        "occurred_at": "2026-11-23T09:05:00+08:00",
        "chat_type": "group",
        "conversation_key": room,
        "sender_key": sender,
        "mentioned_bot": True,
        "text": text,
    }


def post_and_process(api_client, event):
    from apps.workflows.process_event import process_pending_events

    resp = api_client.post("/api/gateway/v1/events", data=event, content_type="application/json")
    assert resp.status_code == 202
    process_pending_events()
    return resp


class FakeModel:
    """假模型注入：CI 与业务测试不访问真实供应商。"""

    def __init__(self, result=None, exc=None):
        self.result = result
        self.exc = exc
        self.calls = []

    def extract(self, request):
        self.calls.append(request)
        if self.exc is not None:
            raise self.exc
        return self.result


def inject_model(monkeypatch, fake):
    import apps.interpretation.providers.http_model as http_model

    monkeypatch.setattr(http_model, "get_provider", lambda: fake)
    return fake


class TestAc4MatchConflict:
    def test_duplicate_claims_and_no_friend_keep_expected_count(self, two_classes, api_client):
        """AC-4：两个群名片声称同一学号 + 一名学生非好友 → 应收数不变、异常转人工复核、无错误私信。"""
        members = [
            {"contact_key": "contact_s001", "nickname": "S001 张一", "is_friend": True},
            {"contact_key": "contact_dup1", "nickname": "S002 李二", "is_friend": True},
            {"contact_key": "contact_dup2", "nickname": "S002 李二二号", "is_friend": True},
            {"contact_key": "contact_s004", "nickname": "S004 赵四", "is_friend": False},
        ]
        resp = api_client.post(
            "/api/gateway/v1/roster-snapshots",
            data={"bot_key": two_classes.bot.bot_key, "room_key": "room_a", "snapshot_at": "", "members": members},
            content_type="application/json",
        )
        assert resp.status_code == 200
        result = resp.json()
        assert {m["student_no"] for m in result["matched"]} == {"S001"}
        assert len(result["conflicts"]) == 1 and result["conflicts"][0]["student_no"] == "S002"
        assert {n["student_no"] for n in result["no_friend"]} == {"S004"}

        from apps.delivery.models import Issue, OutboundJob
        from apps.notices.models import Assignment

        assert Issue.objects.filter(kind=Issue.KIND_MATCH_CONFLICT).exists(), "匹配冲突转人工复核"
        assert Issue.objects.filter(kind=Issue.KIND_NO_FRIEND).exists()
        assert not OutboundJob.objects.filter(target_type="direct").exists(), "匹配阶段不发送任何私信"

        post_and_process(api_client, group_event(two_classes.bot, text="第二组周四18点前交实训报告。"))
        assert Assignment.objects.count() == 4, "原应收数保持不变"

    def test_exception_page_shows_match_conflicts(self, two_classes, api_client, django_user_model):
        from django.test import Client

        api_client.post(
            "/api/gateway/v1/roster-snapshots",
            data={
                "bot_key": two_classes.bot.bot_key,
                "room_key": "room_a",
                "snapshot_at": "",
                "members": [
                    {"contact_key": "c1", "nickname": "S001 张一", "is_friend": True},
                    {"contact_key": "c2", "nickname": "S001 张一备份", "is_friend": True},
                ],
            },
            content_type="application/json",
        )
        client = Client()
        client.login(username="owner_a", password="pw")
        resp = client.get(f"/classes/{two_classes.class_a.id}/exceptions/")
        assert "匹配冲突" in resp.content.decode("utf-8")


class TestAc7DateAmbiguity:
    def test_ambiguous_revise_lists_candidates_and_keeps_original(self, two_classes, api_client, monkeypatch):
        """AC-7：两门课同名“实训”、老师说“实训延期到周五前” → 列候选询问，原通知不变。"""
        from apps.interpretation.schemas import ExtractResult, ReviseChanges

        post_and_process(api_client, group_event(two_classes.bot, msg_id="g1", text="第二组周四18点前交实训报告。"))
        post_and_process(api_client, group_event(two_classes.bot, msg_id="g2", text="第二组周五18点前交实训总结。"))

        fake = FakeModel(
            result=ExtractResult(
                intent="revise",
                target_hint="实训",
                changes=ReviseChanges(due_at=None),
                questions=[],
            )
        )
        inject_model(monkeypatch, fake)
        post_and_process(api_client, group_event(two_classes.bot, msg_id="r1", text="实训延期到周五前。"))
        assert fake.calls, "歧义表达触发了模型解析"

        from apps.delivery.models import OutboundJob
        from apps.notices.models import Notice

        clarify = OutboundJob.objects.filter(kind="clarify").order_by("-created_at").first()
        assert clarify is not None
        body = clarify.text
        assert "WL-001" in body and "WL-002" in body, "列出候选事项"
        assert "请指明" in body, "询问具体事项"
        assert Notice.objects.get(short_code="WL-001").current_revision == 1, "原通知不变"
        assert Notice.objects.get(short_code="WL-002").current_revision == 1


class TestModelReplacement:
    def test_fake_model_publish_intent_auto_publishes(self, two_classes, api_client, monkeypatch):
        """更换模型后业务测试仍通过：假模型 publish 意图 → 自动发布并群内回短码/应收人数。"""
        from datetime import datetime

        from apps.interpretation.schemas import ExtractResult, PublishItem

        fake = FakeModel(
            result=ExtractResult(
                intent="publish",
                items=[
                    PublishItem(
                        title="提交家长回执",
                        audience_type="class",
                        audience_label="",
                        due_at=datetime(2026, 11, 28, 10, 0, tzinfo=UTC),
                        remind_before_minutes=None,
                        submission_method=None,
                        evidence="全体同学请在本周五前交家长回执",
                    )
                ],
            )
        )
        inject_model(monkeypatch, fake)
        post_and_process(
            api_client,
            group_event(two_classes.bot, text="全体同学请在本周五前交家长回执。"),
        )
        assert fake.calls, "确定性解析失败后调用模型"

        from apps.delivery.models import OutboundJob
        from apps.notices.models import Notice

        notice = Notice.objects.get(short_code="WL-001")
        assert notice.status == Notice.STATUS_ACTIVE
        assert notice.assignment_set.count() == 7, "全班应收人数"
        ack = OutboundJob.objects.filter(kind="ack").first()
        assert "应收 7 人" in ack.text, "群内返回短码/截止时间/应收人数"

    def test_model_timeout_degrades_to_draft_then_manual_publish(self, two_classes, api_client, monkeypatch):
        """API Key 失效/超时 → 群内返回草稿问题；班委在网站手工补全发布。"""
        fake = FakeModel(exc=TimeoutError("api key invalid"))
        inject_model(monkeypatch, fake)
        post_and_process(
            api_client,
            group_event(two_classes.bot, text="全体同学请在本周五前交家长回执。"),
        )
        from apps.delivery.models import OutboundJob
        from apps.notices.models import Notice

        draft = Notice.objects.filter(status=Notice.STATUS_DRAFT).first()
        assert draft is not None and draft.pending_questions, "保留草稿供班委手填"
        clarify = OutboundJob.objects.filter(kind="clarify").first()
        assert clarify is not None, "群内返回草稿问题"
        assert not Notice.objects.filter(status=Notice.STATUS_ACTIVE).exists(), "无通知落库"

        from django.test import Client

        client = Client()
        client.login(username="teacher_a", password="pw")
        resp = client.post(
            f"/classes/{two_classes.class_a.id}/notices/{draft.short_code}/actions/",
            data={
                "action": "publish",
                "title": "提交家长回执",
                "audience_type": "class",
                "audience_label": "",
                "due_at": "2026-11-28 18:00",
                "remind_before_minutes": "",
            },
        )
        assert resp.status_code == 302, "网站手工补全发布成功"
        assert Notice.objects.filter(status=Notice.STATUS_ACTIVE, short_code="WL-001").exists()
        assert not Notice.objects.filter(status=Notice.STATUS_DRAFT).exists(), "草稿发布后清除"

    def test_model_output_with_invalid_evidence_rejected(self, two_classes, api_client, monkeypatch):
        """模型输出证据不符 → 校验失败保留草稿。"""
        from datetime import datetime

        from apps.interpretation.schemas import ExtractResult, PublishItem

        fake = FakeModel(
            result=ExtractResult(
                intent="publish",
                items=[
                    PublishItem(
                        title="编造的事项",
                        audience_type="class",
                        audience_label="",
                        due_at=datetime(2026, 11, 28, 10, 0, tzinfo=UTC),
                        remind_before_minutes=None,
                        submission_method=None,
                        evidence="原文中不存在的证据",
                    )
                ],
            )
        )
        inject_model(monkeypatch, fake)
        post_and_process(api_client, group_event(two_classes.bot, text="全体同学请在本周五前交家长回执。"))
        from apps.notices.models import Notice

        assert not Notice.objects.filter(status=Notice.STATUS_ACTIVE).exists(), "证据不符不发布"
        assert Notice.objects.filter(status=Notice.STATUS_DRAFT).exists(), "降级草稿"

    def test_model_output_with_contact_fields_rejected(self, two_classes):
        """模型输出含联系人字段 → Pydantic 拒绝额外字段。"""
        from pydantic import ValidationError

        from apps.interpretation.schemas import ExtractResult

        with pytest.raises(ValidationError):
            ExtractResult.model_validate(
                {"intent": "unknown", "questions": ["请补充信息"], "contact_key": "contact_07"}
            )
