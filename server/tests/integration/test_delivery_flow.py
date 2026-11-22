"""阶段 2 集成测试：命令结果回报、重试退避、补联与 unknown 判定。"""

import uuid

import pytest

pytestmark = pytest.mark.django_db


def group_event(bot, msg_id="g1", text="第二组周四18点前交实训报告，提前两小时提醒。"):
    return {
        "schema_version": 1,
        "event_id": str(uuid.uuid4()),
        "bot_key": bot.bot_key,
        "source_message_id": msg_id,
        "occurred_at": "2026-11-23T09:05:00+08:00",
        "chat_type": "group",
        "conversation_key": "room_a",
        "sender_key": "teacher_03",
        "mentioned_bot": True,
        "text": text,
    }


@pytest.fixture
def published(two_classes, api_client):
    resp = api_client.post("/api/gateway/v1/events", data=group_event(two_classes.bot), content_type="application/json")
    assert resp.status_code == 202
    from apps.workflows.process_event import process_pending_events

    process_pending_events()
    from apps.notices.models import Notice

    return Notice.objects.get(short_code="WL-001")


def claim_initial(api_client, bot, published):
    hb = api_client.post(
        "/api/gateway/v1/heartbeat",
        data={"bot_key": bot.bot_key, "account_fingerprint": "fp-test", "instance_id": "gw1", "epoch": 1},
        content_type="application/json",
    ).json()
    resp = api_client.post(
        "/api/gateway/v1/commands/claim",
        data={"bot_key": bot.bot_key, "lease_token": hb["lease_token"], "batch_size": 50},
        content_type="application/json",
    )
    commands = resp.json()["commands"]
    return hb, next(c for c in commands if c["kind"] == "initial")


def report(api_client, bot, command_id, lease_token, status, error_code=None):
    return api_client.post(
        f"/api/gateway/v1/commands/{command_id}/result",
        data={
            "command_id": command_id,
            "lease_token": lease_token,
            "status": status,
            "executed_at": "2026-11-23T09:05:04+08:00",
            "provider_message_id": None,
            "error_code": error_code,
        },
        content_type="application/json",
    )


class TestResultReport:
    def test_accepted_then_idempotent_replay(self, two_classes, api_client, published):
        hb, command = claim_initial(api_client, two_classes.bot, published)
        first = report(api_client, two_classes.bot, command["command_id"], hb["lease_token"], "accepted")
        assert first.status_code == 200
        assert first.json() == {"status": "accepted", "conflict": False}
        again = report(api_client, two_classes.bot, command["command_id"], hb["lease_token"], "accepted")
        assert again.status_code == 200
        assert again.json()["conflict"] is False

    def test_conflicting_result_keeps_first_and_audits(self, two_classes, api_client, published):
        hb, command = claim_initial(api_client, two_classes.bot, published)
        report(api_client, two_classes.bot, command["command_id"], hb["lease_token"], "accepted")
        conflict = report(api_client, two_classes.bot, command["command_id"], hb["lease_token"], "failed", "SEND_REJECTED")
        assert conflict.status_code == 200
        assert conflict.json() == {"status": "accepted", "conflict": True}
        from apps.delivery.models import Issue, OutboundJob

        job = OutboundJob.objects.get(pk=command["command_id"])
        assert job.state == "accepted", "状态不被覆盖"
        assert Issue.objects.filter(kind=Issue.KIND_RESULT_CONFLICT).exists()

    def test_unknown_result_no_auto_resend(self, two_classes, api_client, published):
        hb, command = claim_initial(api_client, two_classes.bot, published)
        resp = report(api_client, two_classes.bot, command["command_id"], hb["lease_token"], "unknown", "CRASH_AFTER_SEND")
        assert resp.json()["status"] == "unknown"
        from apps.delivery.models import Issue, OutboundJob

        job = OutboundJob.objects.get(pk=command["command_id"])
        assert job.state == "unknown"
        assert Issue.objects.filter(kind=Issue.KIND_UNKNOWN_RESULT).exists()
        assert not OutboundJob.objects.filter(
            notice=published, kind="initial", state="queued"
        ).exists(), "unknown 无自动补发"


class TestRetryBackoff:
    def test_transient_failure_retries_then_lists(self, two_classes, api_client, published, frozen_now):
        hb, command = claim_initial(api_client, two_classes.bot, published)
        from apps.delivery.models import OutboundJob

        job = OutboundJob.objects.get(pk=command["command_id"])
        for _ in range(3):
            resp = report(api_client, two_classes.bot, command["command_id"], hb["lease_token"], "failed", "PROVIDER_TIMEOUT")
            assert resp.json()["status"] == "retry"
            job.refresh_from_db()
            assert job.state == "queued"
            assert job.attempt <= 3

        fourth = report(api_client, two_classes.bot, command["command_id"], hb["lease_token"], "failed", "PROVIDER_TIMEOUT")
        assert fourth.json()["status"] == "failed"
        job.refresh_from_db()
        assert job.state == "failed"
        from apps.delivery.models import Issue

        assert Issue.objects.filter(kind=Issue.KIND_SEND_FAILED).exists()

    def test_contact_invalid_goes_to_recontact_list(self, two_classes, api_client, published):
        hb, command = claim_initial(api_client, two_classes.bot, published)
        resp = report(api_client, two_classes.bot, command["command_id"], hb["lease_token"], "failed", "CONTACT_NOT_FRIEND")
        assert resp.json()["status"] == "failed"
        from apps.delivery.models import Issue, OutboundJob

        job = OutboundJob.objects.get(pk=command["command_id"])
        assert job.attempt == 0, "联系人失效不重试"
        assert Issue.objects.filter(kind=Issue.KIND_NO_FRIEND).exists()


class TestStaleLeaseSweep:
    def test_lease_expired_without_report_becomes_unknown(self, two_classes, api_client, published, frozen_now):
        hb, command = claim_initial(api_client, two_classes.bot, published)
        from apps.delivery.services import sweep_stale_leases

        frozen_now.advance(minute=5)
        swept = sweep_stale_leases()
        assert swept >= 1
        from apps.delivery.models import Issue, OutboundJob

        job = OutboundJob.objects.get(pk=command["command_id"])
        assert job.state == "unknown"
        assert Issue.objects.filter(kind=Issue.KIND_UNKNOWN_RESULT, command_id=job.id).exists()


@pytest.mark.django_db(transaction=True)
def test_postgres_concurrent_claims_are_disjoint():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from django.db import connection, connections
    from django.utils import timezone

    from apps.delivery.models import GatewaySession, OutboundJob
    from apps.delivery.services import claim_jobs
    from apps.roster.models import BotAccount

    if connection.vendor != "postgresql":
        pytest.skip("需要 PostgreSQL 行锁")
    bot = BotAccount.objects.create(bot_key="parallel")
    GatewaySession.objects.create(bot=bot, instance_id="gw", epoch=1, lease_token="lease")
    for index in range(10):
        OutboundJob.objects.create(bot=bot, dedupe_key=str(index), kind="ack", run_at=timezone.now(),
                                   target_type="direct", target_key="test", text="test")
    barrier = Barrier(2, timeout=10)

    def claim():
        try:
            barrier.wait()
            commands, _ = claim_jobs(bot, "lease", 5)
            return {item["command_id"] for item in commands}
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = [future.result() for future in [pool.submit(claim), pool.submit(claim)]]
    assert len(first) == len(second) == 5
    assert first.isdisjoint(second)
