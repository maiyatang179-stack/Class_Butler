"""阶段 3 验收：回执三级定位、提醒复查、修订版本、生命周期与离线恢复（AC-1/5/8/9）。"""

import uuid
from datetime import UTC

import pytest

pytestmark = pytest.mark.django_db


def group_event(bot, room="room_a", sender="teacher_03", msg_id="g1", mentioned=True, text=""):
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


def direct_event(bot, sender, text, msg_id):
    return {
        "schema_version": 1,
        "event_id": str(uuid.uuid4()),
        "bot_key": bot.bot_key,
        "source_message_id": msg_id,
        "occurred_at": "2026-11-23T10:00:00+08:00",
        "chat_type": "direct",
        "conversation_key": sender,
        "sender_key": sender,
        "mentioned_bot": False,
        "text": text,
    }


def post_and_process(api_client, event):
    from apps.workflows.process_event import process_pending_events

    resp = api_client.post("/api/gateway/v1/events", data=event, content_type="application/json")
    assert resp.status_code == 202
    process_pending_events()
    return resp


def publish_a(api_client, bot, msg_id="g1", text="第二组周四18点前交实训报告，提前两小时提醒。"):
    return post_and_process(api_client, group_event(bot, msg_id=msg_id, text=text))


def last_dm(bot, contact_key):
    from apps.delivery.models import OutboundJob

    job = (
        OutboundJob.objects.filter(target_type="direct", target_key=contact_key, kind=OutboundJob.KIND_ACK)
        .order_by("-created_at")
        .first()
    )
    return job.text if job else ""


def assignment_of(short_code, student_no):
    from apps.notices.models import Assignment

    return Assignment.objects.get(notice__short_code=short_code, student__student_no=student_no)


class TestAc1TwoClassesSameTitle:
    def test_cross_class_student_gets_candidates_then_choice(self, two_classes, api_client):
        """AC-1：A/B 班各发布同名任务，跨班学生回复“完成”→ 两项候选；选择 A 后仅 A 变化。"""
        publish_a(api_client, two_classes.bot, msg_id="ga", text="第二组周五18点前交报名表。")
        post_and_process(
            api_client,
            group_event(two_classes.bot, room="room_b", sender="teacher_b1", msg_id="gb",
                        text="第一组周五18点前交报名表。"),
        )
        post_and_process(
            api_client, direct_event(two_classes.bot, "contact_x001", "完成", "d1")
        )
        dm = last_dm(two_classes.bot, "contact_x001")
        assert "物流一班" in dm and "WL-001" in dm
        assert "计算机二班" in dm and "JS-001" in dm
        assert "第 N 项" in dm

        post_and_process(api_client, direct_event(two_classes.bot, "contact_x001", "第 1 项", "d2"))
        a = assignment_of("WL-001", "X001")
        b = assignment_of("JS-001", "X001")
        assert a.done_at is not None, "选择第 1 项后 A 班该生完成"
        assert b.done_at is None and b.ack_at is None, "B 班保持未确认"


class TestReceiptThreeLevel:
    def test_short_code_direct_locate(self, two_classes, api_client):
        publish_a(api_client, two_classes.bot)
        post_and_process(api_client, direct_event(two_classes.bot, "contact_s001", "WL-001 完成", "d1"))
        assert assignment_of("WL-001", "S001").done_at is not None

    def test_single_candidate_auto_confirm(self, two_classes, api_client):
        publish_a(api_client, two_classes.bot)
        post_and_process(api_client, direct_event(two_classes.bot, "contact_s002", "完成了", "d1"))
        assert assignment_of("WL-001", "S002").done_at is not None

    def test_repeat_receipt_keeps_first_timestamps(self, two_classes, api_client, frozen_now):
        """首达优先：连续两次完成 → 首次时间保留；先完成后收到 → 确认时间补填。"""
        publish_a(api_client, two_classes.bot)
        post_and_process(api_client, direct_event(two_classes.bot, "contact_s001", "WL-001 完成", "d1"))
        first = assignment_of("WL-001", "S001")
        first_done = first.done_at
        assert first_done is not None and first.ack_at is not None, "完成时同时补填首次确认时间"

        frozen_now.advance(minute=5)
        post_and_process(api_client, direct_event(two_classes.bot, "contact_s001", "WL-001 完成", "d2"))
        again = assignment_of("WL-001", "S001")
        assert again.done_at == first_done, "重复完成不覆盖首次时间"

        post_and_process(api_client, direct_event(two_classes.bot, "contact_s001", "WL-001 收到", "d3"))
        third = assignment_of("WL-001", "S001")
        assert third.done_at == first_done, "完成状态不被收到覆盖"

    def test_ack_only_fills_ack_at(self, two_classes, api_client):
        publish_a(api_client, two_classes.bot)
        post_and_process(api_client, direct_event(two_classes.bot, "contact_s001", "WL-001 收到", "d1"))
        a = assignment_of("WL-001", "S001")
        assert a.ack_at is not None and a.done_at is None

    def test_choice_expired_after_10_minutes(self, two_classes, api_client, frozen_now):
        publish_a(api_client, two_classes.bot, msg_id="g1", text="第二组周五18点前交报名表。")
        post_and_process(api_client, group_event(two_classes.bot, msg_id="g2", text="第二组周六18点前交实验记录。"))
        post_and_process(api_client, direct_event(two_classes.bot, "contact_x001", "完成", "d1"))
        frozen_now.advance(minute=11)
        post_and_process(api_client, direct_event(two_classes.bot, "contact_x001", "第 1 项", "d2"))
        dm = last_dm(two_classes.bot, "contact_x001")
        assert "已过期" in dm, "超过 10 分钟的编号选择提示回发短码"
        assert assignment_of("WL-001", "X001").done_at is None

    def test_new_notice_supersedes_old_choice_list(self, two_classes, api_client):
        """候选期间新通知到达 → 旧列表失效，回发短码仍准确定位。"""
        publish_a(api_client, two_classes.bot, msg_id="g1", text="第二组周五18点前交报名表。")
        publish_a(api_client, two_classes.bot, msg_id="g2", text="第二组周六18点前交实验记录。")
        post_and_process(api_client, direct_event(two_classes.bot, "contact_x001", "完成", "d1"))
        from apps.delivery.models import ReplyChoice

        first_choice = ReplyChoice.objects.get(bot=two_classes.bot, sender_key="contact_x001")

        publish_a(api_client, two_classes.bot, msg_id="g3", text="第二组周日18点前交小组作业。")
        post_and_process(api_client, direct_event(two_classes.bot, "contact_x001", "完成", "d2"))
        first_choice.refresh_from_db()
        assert first_choice.superseded is True, "新列表产生后旧列表失效"

        post_and_process(api_client, direct_event(two_classes.bot, "contact_x001", "WL-001 完成", "d3"))
        assert assignment_of("WL-001", "X001").done_at is not None, "回发短码仍准确定位"

    def test_unknown_sender_gets_binding_help_only(self, two_classes, api_client):
        publish_a(api_client, two_classes.bot)
        post_and_process(api_client, direct_event(two_classes.bot, "contact_stranger", "WL-001 完成", "d1"))
        dm = last_dm(two_classes.bot, "contact_stranger")
        assert "绑定" in dm
        from apps.notices.models import Assignment

        assert Assignment.objects.filter(done_at__isnull=False).count() == 0, "无进度变化"

    def test_foreign_and_missing_code_same_message(self, two_classes, api_client):
        """无权访问的编号和不存在的编号使用相同提示。"""
        publish_a(api_client, two_classes.bot)
        post_and_process(api_client, direct_event(two_classes.bot, "contact_s001", "JS-001 完成", "d1"))
        foreign = last_dm(two_classes.bot, "contact_s001")
        post_and_process(api_client, direct_event(two_classes.bot, "contact_s001", "ZZ-999 完成", "d2"))
        missing = last_dm(two_classes.bot, "contact_s001")
        assert foreign == missing

    def test_group_receipt_not_counted(self, two_classes, api_client):
        """群消息中的“收到”不计为个人回执。"""
        publish_a(api_client, two_classes.bot)
        post_and_process(
            api_client,
            group_event(two_classes.bot, sender="teacher_03", msg_id="g9", text="收到"),
        )
        from apps.notices.models import Assignment

        assert Assignment.objects.filter(ack_at__isnull=False).count() == 0


class TestAc5PartialProgress:
    def test_reminder_only_to_unfinished_and_counts_add_up(self, two_classes, api_client, frozen_now):
        """AC-5：甲完成、乙确认、丙沉默 → 到时仅乙丙有提醒；三类进度合计等于应收数。"""
        publish_a(api_client, two_classes.bot)
        post_and_process(api_client, direct_event(two_classes.bot, "contact_s001", "WL-001 完成", "d1"))
        post_and_process(api_client, direct_event(two_classes.bot, "contact_s002", "WL-001 收到", "d2"))

        frozen_now.advance(hour=24 * 3 + 1)
        hb = api_client.post(
            "/api/gateway/v1/heartbeat",
            data={"bot_key": two_classes.bot.bot_key, "account_fingerprint": "fp-test",
                  "instance_id": "gw1", "epoch": 1},
            content_type="application/json",
        ).json()
        resp = api_client.post(
            "/api/gateway/v1/commands/claim",
            data={"bot_key": two_classes.bot.bot_key, "lease_token": hb["lease_token"], "batch_size": 50},
            content_type="application/json",
        )
        commands = resp.json()["commands"]
        reminder_targets = {c["target"]["key"] for c in commands if c["kind"] == "reminder"}
        assert "contact_s001" not in reminder_targets, "完成者无新催办"
        assert {"contact_s002", "contact_s003", "contact_x001"} <= reminder_targets

        from apps.notices.models import Notice
        from apps.notices.services import progress_counts

        counts = progress_counts(Notice.objects.get(short_code="WL-001"))
        assert counts == {"expected": 4, "done": 1, "acked": 1, "pending": 2}
        assert counts["done"] + counts["acked"] + counts["pending"] == counts["expected"]


class TestAc8RevisionAndRosterChange:
    def test_snapshot_survives_group_change(self, two_classes, api_client):
        """发布后学生转组 → 名单快照与首次绑定可追溯。"""
        publish_a(api_client, two_classes.bot)
        from apps.notices.models import Notice, NoticeRevision
        from apps.roster.models import Membership

        Membership.objects.filter(
            classroom=two_classes.class_a, student__student_no="S001"
        ).update(group_key="第三组")
        notice = Notice.objects.get(short_code="WL-001")
        revision = NoticeRevision.objects.get(notice=notice, revision=1)
        assert revision.audience_snapshot[0]["group_key"] == "第二组", "名单快照冻结发布时状态"
        assert assignment_of("WL-001", "S001").target_group_at_publish == "第二组"

    def test_consecutive_delays_bump_version_and_retire_old_reminders(self, two_classes, api_client, frozen_now):
        """AC-8：老师连续延期两次 → 版本连续递增、仅最新提醒版本执行。"""
        publish_a(api_client, two_classes.bot)
        post_and_process(api_client, group_event(two_classes.bot, msg_id="r1", text="实训延期到周五18点前。"))
        post_and_process(api_client, group_event(two_classes.bot, msg_id="r2", text="实训再延期到下周一18点前。"))

        from apps.delivery.models import OutboundJob
        from apps.notices.models import Notice, NoticeRevision

        notice = Notice.objects.get(short_code="WL-001")
        assert notice.current_revision == 3
        assert NoticeRevision.objects.filter(notice=notice).count() == 3
        old_reminders = OutboundJob.objects.filter(
            notice=notice, kind="reminder", revision__lt=3, state="skipped"
        )
        assert old_reminders.count() >= 4, "旧版本提醒全部终止"
        assert OutboundJob.objects.filter(notice=notice, kind="reminder", revision=3).count() == 4

    def test_same_title_revise_lists_candidates(self, two_classes, api_client):
        """AC-7（确定性部分）：两门课同名“实训”延期 → 列候选询问，原通知不变。"""
        publish_a(api_client, two_classes.bot, msg_id="g1", text="第二组周四18点前交实训报告，提前两小时提醒。")
        publish_a(api_client, two_classes.bot, msg_id="g2", text="第二组周五18点前交实训总结。")
        post_and_process(api_client, group_event(two_classes.bot, msg_id="r1", text="实训延期到周五18点前。"))
        from apps.delivery.models import OutboundJob
        from apps.notices.models import Notice

        clarify = OutboundJob.objects.filter(kind="clarify").order_by("-created_at").first()
        assert clarify is not None and "WL-001" in clarify.text and "WL-002" in clarify.text
        assert Notice.objects.get(short_code="WL-001").current_revision == 1, "原通知不变"

    def test_expected_revision_conflict(self, two_classes, api_client):
        from datetime import datetime

        from apps.notices.models import Notice
        from apps.workflows.revise_notice import ReviseError, revise_notice

        publish_a(api_client, two_classes.bot)
        notice = Notice.objects.get(short_code="WL-001")
        with pytest.raises(ReviseError) as e:
            revise_notice(
                notice_id=notice.id, bot=two_classes.bot, actor="teacher_03",
                changes={"due_at": datetime(2026, 11, 30, 10, 0, tzinfo=UTC)},
                expected_revision=99,
            )
        assert e.value.code == "REVISION_CONFLICT"


class TestLifecycle:
    def test_cancel_terminates_pending_and_no_resend(self, two_classes, api_client):
        """取消后恢复服务也不会补发。"""
        publish_a(api_client, two_classes.bot)
        from apps.delivery.models import OutboundJob
        from apps.notices.models import Notice
        from apps.notices.services import cancel_notice

        notice = Notice.objects.get(short_code="WL-001")
        cancel_notice(notice, actor="teacher_03")
        assert not OutboundJob.objects.filter(notice=notice, state="queued").exists()

        hb = api_client.post(
            "/api/gateway/v1/heartbeat",
            data={"bot_key": two_classes.bot.bot_key, "account_fingerprint": "fp-test",
                  "instance_id": "gw1", "epoch": 1},
            content_type="application/json",
        ).json()
        resp = api_client.post(
            "/api/gateway/v1/commands/claim",
            data={"bot_key": two_classes.bot.bot_key, "lease_token": hb["lease_token"], "batch_size": 50},
            content_type="application/json",
        )
        assert resp.json()["commands"] == []

    def test_remove_recipient_marks_revoked(self, two_classes, api_client):
        publish_a(api_client, two_classes.bot)
        from apps.notices.models import Notice, Student
        from apps.notices.services import progress_counts, remove_recipient

        notice = Notice.objects.get(short_code="WL-001")
        student = Student.objects.get(student_no="S003")
        remove_recipient(notice, student, actor="teacher_03")
        assert assignment_of("WL-001", "S003").revoked_at is not None
        assert progress_counts(notice)["expected"] == 3

    def test_closed_notice_accepts_late_receipt(self, two_classes, api_client):
        publish_a(api_client, two_classes.bot)
        from apps.notices.models import Notice
        from apps.notices.services import close_notice

        notice = Notice.objects.get(short_code="WL-001")
        close_notice(notice, actor="teacher_03")
        post_and_process(api_client, direct_event(two_classes.bot, "contact_s001", "WL-001 完成", "d1"))
        assert assignment_of("WL-001", "S001").done_at is not None, "归档后迟交回执仍可处理"


class TestAc9ServiceRecovery:
    def test_offline_backlog_and_expired_tasks_to_review(self, two_classes, api_client, frozen_now):
        """AC-9：断线期间任务积压；恢复后过期任务转入待班委复核、不自动发送。"""
        publish_a(api_client, two_classes.bot)
        from apps.delivery.models import Issue, OutboundJob
        from apps.notices.models import Notice

        notice = Notice.objects.get(short_code="WL-001")
        assert OutboundJob.objects.filter(notice=notice, state="queued").count() >= 5, "待发任务标记积压"

        frozen_now.advance(day=5)
        hb = api_client.post(
            "/api/gateway/v1/heartbeat",
            data={"bot_key": two_classes.bot.bot_key, "account_fingerprint": "fp-test",
                  "instance_id": "gw2", "epoch": 2},
            content_type="application/json",
        ).json()
        resp = api_client.post(
            "/api/gateway/v1/commands/claim",
            data={"bot_key": two_classes.bot.bot_key, "lease_token": hb["lease_token"], "batch_size": 50},
            content_type="application/json",
        )
        assert resp.json()["commands"] == [], "过期任务不自动发送"
        assert Issue.objects.filter(kind=Issue.KIND_EXPIRED_REMINDER).exists(), "过期任务转入待班委复核"
        assert Notice.objects.filter(short_code="WL-001").exists(), "网站仍可查询历史"


class TestUnknownManualReview:
    def test_resolve_issue_with_resend_creates_new_job(self, two_classes, api_client):
        publish_a(api_client, two_classes.bot)
        hb = api_client.post(
            "/api/gateway/v1/heartbeat",
            data={"bot_key": two_classes.bot.bot_key, "account_fingerprint": "fp-test",
                  "instance_id": "gw1", "epoch": 1},
            content_type="application/json",
        ).json()
        claim = api_client.post(
            "/api/gateway/v1/commands/claim",
            data={"bot_key": two_classes.bot.bot_key, "lease_token": hb["lease_token"], "batch_size": 50},
            content_type="application/json",
        ).json()
        command = next(c for c in claim["commands"] if c["kind"] == "initial")
        api_client.post(
            f"/api/gateway/v1/commands/{command['command_id']}/result",
            data={"command_id": command["command_id"], "lease_token": hb["lease_token"],
                  "status": "unknown", "executed_at": "2026-11-23T09:05:04+08:00",
                  "provider_message_id": None, "error_code": "CRASH_AFTER_SEND"},
            content_type="application/json",
        )
        from apps.delivery.models import Issue, OutboundJob
        from apps.delivery.services import resolve_issue

        issue = Issue.objects.get(kind=Issue.KIND_UNKNOWN_RESULT, command_id=command["command_id"])
        before = OutboundJob.objects.filter(kind="initial").count()
        resolve_issue(issue, resolution="人工确认未送达，触发补发", actor="owner_a", resend=True)
        assert OutboundJob.objects.filter(kind="initial").count() == before + 1, "人工确认后补发正常投递"
        issue.refresh_from_db()
        assert issue.status == Issue.STATUS_RESOLVED


@pytest.mark.parametrize("reply", ["尚未完成", "完成了吗？", "没有收到"])
def test_ambiguous_receipt_keeps_progress(two_classes, api_client, reply):
    publish_a(api_client, two_classes.bot)
    post_and_process(api_client, direct_event(two_classes.bot, "contact_s001", f"WL-001 {reply}", "d1"))
    item = assignment_of("WL-001", "S001")
    assert item.done_at is None and item.ack_at is None


def test_choice_preserves_ack_intent(two_classes, api_client):
    publish_a(api_client, two_classes.bot)
    publish_a(api_client, two_classes.bot, "g2", "第二组周五18点前交报名表。")
    post_and_process(api_client, direct_event(two_classes.bot, "contact_s001", "收到", "d1"))
    post_and_process(api_client, direct_event(two_classes.bot, "contact_s001", "第 1 项", "d2"))
    item = assignment_of("WL-001", "S001")
    assert item.ack_at is not None and item.done_at is None


def test_worker_recovers_expired_event_once(two_classes, api_client, frozen_now):
    from apps.delivery.models import InboxEvent
    from apps.notices.models import Notice
    from apps.workflows.process_event import process_pending_events

    event = group_event(two_classes.bot, text="第二组周五18点前交报告。")
    api_client.post("/api/gateway/v1/events", data=event, content_type="application/json")
    from django.utils import timezone
    InboxEvent.objects.update(status="processing", processing_started_at=timezone.now(), processing_attempt=1)
    assert process_pending_events() == []
    frozen_now.advance(minute=10)
    assert process_pending_events() == ["applied"]
    assert process_pending_events() == []
    assert Notice.objects.count() == 1
