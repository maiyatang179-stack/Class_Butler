"""阶段 2 验收：发布与投递（AC-2 消息重放 + 发布事务 + 事件分发 + 领单接管）。"""

import uuid
from datetime import UTC

import pytest

pytestmark = pytest.mark.django_db


def group_event(bot, room="room_a", sender="teacher_03", msg_id="g1", mentioned=True,
                text="第二组周四18点前交实训报告，提前两小时提醒。"):
    return {
        "schema_version": 1,
        "event_id": str(uuid.uuid4()),
        "bot_key": bot.bot_key,
        "source_message_id": msg_id,
        "occurred_at": "2026-11-23T09:05:00+08:00",
        "chat_type": "group",
        "conversation_key": room,
        "sender_key": sender,
        "mentioned_bot": mentioned,
        "text": text,
    }


def post_and_process(api_client, event):
    from apps.workflows.process_event import process_pending_events

    resp = api_client.post("/api/gateway/v1/events", data=event, content_type="application/json")
    assert resp.status_code == 202
    process_pending_events()
    return resp


class TestPublishFlow:
    def test_publish_creates_notice_snapshot_jobs(self, two_classes, api_client):
        resp = post_and_process(api_client, group_event(two_classes.bot))
        from apps.delivery.models import InboxEvent, OutboundJob
        from apps.notices.models import Assignment, Notice, NoticeRevision

        event_id = resp.json()["event_id"]
        assert InboxEvent.objects.get(pk=event_id).status == InboxEvent.STATUS_APPLIED
        notice = Notice.objects.get(short_code="WL-001")
        assert notice.status == Notice.STATUS_ACTIVE
        assert notice.current_revision == 1
        revision = NoticeRevision.objects.get(notice=notice, revision=1)
        assert revision.title == "提交实训报告"
        assert len(revision.audience_snapshot) == 4
        assert Assignment.objects.filter(notice=notice).count() == 4
        assert OutboundJob.objects.filter(notice=notice, kind="initial").count() == 4
        assert OutboundJob.objects.filter(notice=notice, kind="reminder").count() == 4
        assert OutboundJob.objects.filter(notice=notice, kind="ack").count() == 1

    def test_expected_count_equals_assignments(self, two_classes, api_client):
        post_and_process(api_client, group_event(two_classes.bot))
        from apps.notices.models import Notice
        from apps.notices.services import progress_counts

        notice = Notice.objects.get(short_code="WL-001")
        counts = progress_counts(notice)
        assert counts["expected"] == 4
        assert counts["pending"] == 4

    def test_dm_text_uses_template(self, two_classes, api_client):
        post_and_process(api_client, group_event(two_classes.bot))
        from apps.delivery.models import OutboundJob

        job = OutboundJob.objects.filter(kind="initial").first()
        assert job.text.startswith("【物流一班｜WL-001】请在11月26日18:00前提交实训报告。")
        assert "回复 WL-001 收到 或 WL-001 完成" in job.text

    def test_missing_contact_creates_issue_but_counts(self, two_classes, api_client, monkeypatch):
        from apps.roster.models import ContactBinding

        ContactBinding.objects.filter(contact_key="contact_s002").update(status=ContactBinding.STATUS_INVALID)
        post_and_process(api_client, group_event(two_classes.bot))
        from apps.delivery.models import Issue, OutboundJob
        from apps.notices.models import Assignment

        assert Assignment.objects.count() == 4, "缺好友学生仍计入应收数"
        assert OutboundJob.objects.filter(kind="initial").count() == 3
        assert Issue.objects.filter(kind=Issue.KIND_NO_FRIEND).exists()


class TestEventReplay:
    def test_replay_three_times_single_notice(self, two_classes, api_client):
        """AC-2：网关超时重传同一群消息 3 次 → 仅 1 份通知、每人 1 份任务、无重复首发。"""
        event = group_event(two_classes.bot)
        first = api_client.post("/api/gateway/v1/events", data=event, content_type="application/json")
        assert first.status_code == 202
        for _ in range(2):
            again = api_client.post("/api/gateway/v1/events", data=event, content_type="application/json")
            assert again.status_code == 200
            assert again.json()["event_id"] == first.json()["event_id"]

        from apps.workflows.process_event import process_pending_events

        process_pending_events()
        process_pending_events()
        process_pending_events()

        from apps.delivery.models import InboxEvent, OutboundJob
        from apps.notices.models import Assignment, Notice

        assert InboxEvent.objects.count() == 1
        assert Notice.objects.count() == 1
        assert Assignment.objects.count() == 4
        assert OutboundJob.objects.filter(kind="initial").count() == 4

    def test_same_source_id_different_content_conflict(self, two_classes, api_client):
        event = group_event(two_classes.bot)
        api_client.post("/api/gateway/v1/events", data=event, content_type="application/json")
        mutated = dict(event, text="第二组周五20点前交实训报告。")
        second = api_client.post("/api/gateway/v1/events", data=mutated, content_type="application/json")
        assert second.status_code == 200
        assert second.json()["conflict"] is True
        from apps.delivery.models import InboxEvent, Issue

        assert InboxEvent.objects.count() == 1, "原事件不被覆盖"
        assert Issue.objects.filter(kind=Issue.KIND_EVENT_CONFLICT).exists()


class TestEventDispatch:
    def test_hand_typed_nickname_ignored(self, two_classes, api_client):
        post_and_process(api_client, group_event(two_classes.bot, mentioned=False))
        from apps.notices.models import Notice

        assert not Notice.objects.exists()

    def test_at_all_only_ignored(self, two_classes, api_client):
        post_and_process(api_client, group_event(two_classes.bot, mentioned=False, text="@所有人 第二组周四18点前交实训报告。"))
        from apps.notices.models import Notice

        assert not Notice.objects.exists()

    def test_unauthorized_member_command_ignored(self, two_classes, api_client):
        """AC-3 群内侧：普通成员在群发发布命令 → 不创建通知。"""
        post_and_process(api_client, group_event(two_classes.bot, sender="student_plain"))
        from apps.delivery.models import InboxEvent
        from apps.notices.models import Notice

        assert not Notice.objects.exists()
        event = InboxEvent.objects.get()
        assert event.status == InboxEvent.STATUS_IGNORED

    def test_unbound_room_ignored(self, two_classes, api_client):
        post_and_process(api_client, group_event(two_classes.bot, room="room_free"))
        from apps.delivery.models import InboxEvent
        from apps.notices.models import Notice

        assert not Notice.objects.exists()
        assert InboxEvent.objects.get().status == InboxEvent.STATUS_IGNORED

    def test_unknown_audience_degrades_to_draft(self, two_classes, api_client):
        """信息不全（对象不在本班名册）→ 保留草稿 + 群内澄清，不产生通知任务。"""
        post_and_process(api_client, group_event(two_classes.bot, text="不存在的组周四18点前交报告。"))
        from apps.delivery.models import InboxEvent, OutboundJob
        from apps.notices.models import Notice

        event = InboxEvent.objects.get()
        assert event.status == InboxEvent.STATUS_APPLIED
        assert not Notice.objects.filter(status=Notice.STATUS_ACTIVE).exists()
        draft = Notice.objects.filter(status=Notice.STATUS_DRAFT).first()
        assert draft is not None and draft.pending_questions, "草稿保留未决问题"
        assert OutboundJob.objects.filter(kind=OutboundJob.KIND_CLARIFY).exists(), "群内返回草稿问题"

    def test_incomplete_info_degrades_to_draft(self, two_classes, api_client):
        """缺时间指令 → 群内仅返回待补全问题、无通知落库。"""
        post_and_process(api_client, group_event(two_classes.bot, text="第二组尽快交实训报告。"))
        from apps.delivery.models import InboxEvent
        from apps.notices.models import Notice

        assert not Notice.objects.filter(status=Notice.STATUS_ACTIVE).exists()
        event = InboxEvent.objects.get()
        assert event.status == InboxEvent.STATUS_APPLIED
        assert Notice.objects.filter(status=Notice.STATUS_DRAFT, pending_questions__isnull=False).exists()


class TestPublishTransaction:
    def test_db_error_rolls_back_everything(self, two_classes, api_client, monkeypatch):
        event = group_event(two_classes.bot)
        api_client.post("/api/gateway/v1/events", data=event, content_type="application/json")

        from apps.roster.models import AuditEvent

        def boom(*args, **kwargs):
            raise RuntimeError("simulated db failure")

        monkeypatch.setattr(AuditEvent.objects, "create", boom)

        from apps.workflows.process_event import process_pending_events

        process_pending_events()

        from apps.delivery.models import InboxEvent, OutboundJob
        from apps.notices.models import Assignment, Notice, NoticeRevision
        from apps.roster.models import Classroom

        classroom = Classroom.objects.get(pk=two_classes.class_a.pk)
        assert classroom.next_seq == 0, "短码序号回滚"
        assert not Notice.objects.exists()
        assert not NoticeRevision.objects.exists()
        assert not Assignment.objects.exists()
        assert not OutboundJob.objects.exists()
        event = InboxEvent.objects.get()
        assert event.status == InboxEvent.STATUS_PROCESSING, "事件可按租约重新处理"

    def test_cross_class_recipient_rejected(self, two_classes, api_client):
        """收件人必须来自本班有效 membership：向 A 班通知塞入 B 班学生 → 业务层拒绝。"""
        from datetime import datetime

        from apps.notices.models import Assignment
        from apps.roster.models import Student
        from apps.workflows.publish_notice import PublishItem, publish_notice

        student_b = Student.objects.get(student_no="S101")
        item = PublishItem(
            title="越界测试",
            audience_type="class",
            audience_label="",
            due_at=datetime(2026, 11, 30, 10, 0, tzinfo=UTC),
            remind_before_minutes=None,
            evidence="越界测试",
        )
        notice = publish_notice(
            classroom_id=two_classes.class_a.id,
            bot=two_classes.bot,
            sender_key="teacher_03",
            source_event=None,
            item=item,
        )
        assert set(Assignment.objects.filter(notice=notice).values_list("student__student_no", flat=True)) <= {
            "007", "S001", "S002", "S003", "S004", "S005", "X001",
        }
        assert not Assignment.objects.filter(notice=notice, student=student_b).exists()


class TestClaimAndLease:
    def heartbeat(self, api_client, bot, instance="gw1", epoch=1):
        resp = api_client.post(
            "/api/gateway/v1/heartbeat",
            data={
                "bot_key": bot.bot_key,
                "account_fingerprint": "fp-test",
                "instance_id": instance,
                "epoch": epoch,
                "logged_in": True,
                "version": "0.1",
            },
            content_type="application/json",
        )
        assert resp.status_code == 200
        return resp.json()

    def test_claim_returns_commands(self, two_classes, api_client):
        post_and_process(api_client, group_event(two_classes.bot))
        body = self.heartbeat(api_client, two_classes.bot)
        resp = api_client.post(
            "/api/gateway/v1/commands/claim",
            data={"bot_key": two_classes.bot.bot_key, "lease_token": body["lease_token"], "batch_size": 20},
            content_type="application/json",
        )
        assert resp.status_code == 200
        commands = resp.json()["commands"]
        kinds = {c["kind"] for c in commands}
        assert kinds == {"initial", "ack"}
        initial = next(c for c in commands if c["kind"] == "initial")
        assert initial["notice_code"] == "WL-001"
        assert initial["target"]["type"] == "direct"
        assert initial["schema_version"] == 1

    def test_old_epoch_instance_rejected(self, two_classes, api_client):
        """新实例接管后旧实例领单 → 409 LEASE_STALE。"""
        post_and_process(api_client, group_event(two_classes.bot))
        old = self.heartbeat(api_client, two_classes.bot, instance="gw1", epoch=1)
        self.heartbeat(api_client, two_classes.bot, instance="gw2", epoch=2)
        resp = api_client.post(
            "/api/gateway/v1/commands/claim",
            data={"bot_key": two_classes.bot.bot_key, "lease_token": old["lease_token"], "batch_size": 5},
            content_type="application/json",
        )
        assert resp.status_code == 409
        assert resp.json()["code"] == "LEASE_STALE"

    def test_account_switch_pauses_claim(self, two_classes, api_client):
        post_and_process(api_client, group_event(two_classes.bot))
        resp = api_client.post(
            "/api/gateway/v1/heartbeat",
            data={
                "bot_key": two_classes.bot.bot_key,
                "account_fingerprint": "fp-other-account",
                "instance_id": "gw1",
                "epoch": 1,
            },
            content_type="application/json",
        )
        assert resp.status_code == 409
        assert resp.json()["code"] == "ACCOUNT_SWITCHED"
        two_classes.bot.refresh_from_db()
        assert two_classes.bot.paused is True

    def test_reminder_skipped_when_done(self, two_classes, api_client, frozen_now):
        """完成者无新催办：提醒到时仅未完成者收到。"""
        post_and_process(api_client, group_event(two_classes.bot))
        from apps.notices.models import Assignment, Notice

        notice = Notice.objects.get(short_code="WL-001")
        done_student = Assignment.objects.filter(notice=notice).first()
        done_student.done_at = frozen_now.now()
        done_student.save(update_fields=["done_at"])

        frozen_now.advance(hour=24 * 3 + 1)
        body = self.heartbeat(api_client, two_classes.bot)
        resp = api_client.post(
            "/api/gateway/v1/commands/claim",
            data={"bot_key": two_classes.bot.bot_key, "lease_token": body["lease_token"], "batch_size": 50},
            content_type="application/json",
        )
        commands = resp.json()["commands"]
        reminder_targets = {c["target"]["key"] for c in commands if c["kind"] == "reminder"}
        assert done_student.student.student_no.lower() not in reminder_targets
        skipped = resp.json()["skipped"]
        assert any("已完成" in s["reason"] for s in skipped)

    def test_cancelled_notice_skipped(self, two_classes, api_client, frozen_now):
        post_and_process(api_client, group_event(two_classes.bot))
        from apps.notices.models import Notice

        Notice.objects.update(status=Notice.STATUS_CANCELLED)
        frozen_now.advance(hour=1)
        body = self.heartbeat(api_client, two_classes.bot)
        resp = api_client.post(
            "/api/gateway/v1/commands/claim",
            data={"bot_key": two_classes.bot.bot_key, "lease_token": body["lease_token"], "batch_size": 50},
            content_type="application/json",
        )
        assert resp.json()["commands"] == []
        assert resp.json()["skipped"], "取消后所有任务被跳过"


class TestConnectionStatus:
    def test_stale_heartbeat_marks_check_needed(self, two_classes, api_client, frozen_now):
        api_client.post(
            "/api/gateway/v1/heartbeat",
            data={"bot_key": two_classes.bot.bot_key, "account_fingerprint": "fp-test", "instance_id": "gw1", "epoch": 1},
            content_type="application/json",
        )
        from apps.delivery.services import connection_status

        assert connection_status(two_classes.bot)["status"] == "正常"
        frozen_now.advance(minute=1)
        assert connection_status(two_classes.bot)["status"] == "连接待检查"
