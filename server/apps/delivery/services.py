"""投递域服务：领单复检、租约、重试退避与连接状态。"""

from datetime import timedelta

from django.conf import settings
from django.db import connection, transaction
from django.db.models import Max
from django.utils import timezone

from apps.delivery.models import GatewaySession, Issue, OutboundJob

RETRY_DELAYS_SECONDS = [10, 60, 300]

RETRYABLE_ERROR_CODES = {"SEND_REJECTED", "PROVIDER_TIMEOUT", "PROVIDER_BUSY"}

CONTACT_INVALID_CODES = {"CONTACT_NOT_FRIEND", "CONTACT_INVALID"}


def _locked(queryset):
    """PostgreSQL 用 SKIP LOCKED；SQLite 不支持 FOR UPDATE，退化为普通锁。"""
    if connection.vendor == "postgresql":
        return queryset.select_for_update(skip_locked=True)
    return queryset.select_for_update()


def recheck_job(job: OutboundJob) -> str | None:
    """领单复检：返回 None 表示可执行，否则返回跳过/失败原因。"""
    from apps.notices.models import Notice

    if job.notice_id:
        notice = Notice.objects.filter(pk=job.notice_id).only("status", "current_revision").first()
        if notice is None:
            return "通知不存在"
        if notice.status in (Notice.STATUS_CANCELLED, Notice.STATUS_CLOSED):
            return "通知已取消或已归档"
        if job.revision != notice.current_revision and job.kind in (
            OutboundJob.KIND_REMINDER,
            OutboundJob.KIND_CHANGE,
        ):
            return "任务版本不是通知当前版本"
        latest = notice.noticerevision_set.filter(revision=notice.current_revision).first()
        if latest and latest.due_at and timezone.now() > latest.due_at:
            if job.kind == OutboundJob.KIND_REMINDER:
                return "提醒时间已过截止时间"
            if job.kind == OutboundJob.KIND_INITIAL:
                return "首次通知已过截止时间，转待班委复核"
            if job.kind == OutboundJob.KIND_ACK:
                return "群内回应已过截止时间"
    if job.assignment_id:
        assignment = job.assignment
        if assignment.revoked_at is not None:
            return "收件人已被移除"
        if job.kind == OutboundJob.KIND_REMINDER and assignment.done_at is not None:
            return "学生已完成，无需催办"
    return None


def claim_jobs(bot, lease_token: str, batch_size: int) -> tuple[list, list]:
    """网关领单：校验租约 → SKIP LOCKED 领取到时任务 → 逐行复检 → leased。"""
    now = timezone.now()
    session = GatewaySession.objects.filter(bot=bot, lease_token=lease_token).first()
    if session is None:
        raise LeaseError("LEASE_INVALID", "租约不存在")
    if session.lease_until and session.lease_until < now:
        raise LeaseError("LEASE_EXPIRED", "租约已过期")
    max_epoch = GatewaySession.objects.filter(bot=bot).aggregate(m=Max("epoch"))["m"] or 0
    if session.epoch < max_epoch:
        raise LeaseError("LEASE_STALE", "已有更新的接入实例接管，旧租约失效")
    if bot.paused:
        return [], []

    with transaction.atomic():
        jobs = list(
            _locked(OutboundJob.objects.filter(bot=bot, state=OutboundJob.STATE_QUEUED, run_at__lte=now))
            .order_by("run_at")[:batch_size]
        )
        commands, skipped = [], []
        for job in jobs:
            if job.kind in (OutboundJob.KIND_REMINDER, OutboundJob.KIND_CHANGE) and not job.target_key:
                job.state = OutboundJob.STATE_FAILED
                job.last_error = "联系人未绑定，进入补联清单"
                job.save(update_fields=["state", "last_error", "updated_at"])
                Issue.objects.get_or_create(
                    kind=Issue.KIND_NO_FRIEND,
                    bot=bot,
                    command_id=job.id,
                    notice_code=job.notice.short_code if job.notice_id else "",
                    defaults={
                        "classroom_id": job.notice.classroom_id if job.notice_id else None,
                        "detail": "学生尚未绑定有效好友，任务失败并进入补联清单（保留应收数）",
                    },
                )
                continue
            reason = recheck_job(job)
            if reason:
                job.state = OutboundJob.STATE_SKIPPED
                job.last_error = reason
                job.save(update_fields=["state", "last_error", "updated_at"])
                skipped.append({"command_id": str(job.id), "reason": reason})
                if "转待班委复核" in reason or "已过截止时间" in reason:
                    Issue.objects.get_or_create(
                        kind=Issue.KIND_EXPIRED_REMINDER,
                        bot=bot,
                        command_id=job.id,
                        notice_code=job.notice.short_code if job.notice_id else "",
                        defaults={
                            "classroom_id": job.notice.classroom_id if job.notice_id else None,
                            "detail": reason,
                        },
                    )
                continue
            job.state = OutboundJob.STATE_LEASED
            job.lease_until = now + timedelta(seconds=settings.GATEWAY_LEASE_SECONDS)
            job.save(update_fields=["state", "lease_until", "updated_at"])
            commands.append(job_to_command(job, lease_token))
        return commands, skipped


def job_to_command(job: OutboundJob, lease_token: str) -> dict:

    expires_at = None
    if job.notice_id:
        notice = job.notice
        latest = notice.noticerevision_set.filter(revision=notice.current_revision).first()
        if latest and latest.due_at:
            expires_at = latest.due_at.isoformat()
    return {
        "schema_version": 1,
        "command_id": str(job.id),
        "lease_token": lease_token,
        "action": "send_text",
        "kind": job.kind,
        "target": {"type": job.target_type, "key": job.target_key},
        "notice_code": job.notice.short_code if job.notice_id else None,
        "revision": job.revision,
        "expires_at": expires_at,
        "text": job.text,
    }


class LeaseError(Exception):
    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(message)


def apply_result(bot, command_id, result: dict) -> dict:
    """结果回报：幂等、冲突审计、退避重试、补联与 unknown 判定。"""
    with transaction.atomic():
        job = OutboundJob.objects.select_for_update().get(pk=command_id, bot=bot)
        status = result["status"]
        error_code = result.get("error_code")

        if job.state in (
            OutboundJob.STATE_ACCEPTED,
            OutboundJob.STATE_FAILED,
            OutboundJob.STATE_UNKNOWN,
        ):
            if job.state == status:
                return {"status": job.state, "conflict": False}
            Issue.objects.create(
                kind=Issue.KIND_RESULT_CONFLICT,
                bot=bot,
                command_id=job.id,
                notice_code=job.notice.short_code if job.notice_id else "",
                detail=f"命令 {command_id} 先报 {job.state} 后报 {status}，保留首次结果并转人工复核",
            )
            return {"status": job.state, "conflict": True}

        if status == "accepted":
            job.state = OutboundJob.STATE_ACCEPTED
            job.last_error = ""
            job.save(update_fields=["state", "last_error", "updated_at"])
            return {"status": job.state, "conflict": False}

        if status == "failed":
            if error_code in CONTACT_INVALID_CODES:
                job.state = OutboundJob.STATE_FAILED
                job.last_error = error_code or ""
                job.save(update_fields=["state", "last_error", "updated_at"])
                Issue.objects.create(
                    kind=Issue.KIND_NO_FRIEND,
                    bot=bot,
                    command_id=job.id,
                    notice_code=job.notice.short_code if job.notice_id else "",
                    detail="联系人已失效，直接进入补联清单",
                )
                return {"status": job.state, "conflict": False}
            if job.attempt < len(RETRY_DELAYS_SECONDS):
                job.attempt += 1
                delay = RETRY_DELAYS_SECONDS[job.attempt - 1]
                job.state = OutboundJob.STATE_QUEUED
                job.run_at = timezone.now() + timedelta(seconds=delay)
                job.last_error = error_code or ""
                job.save(update_fields=["attempt", "state", "run_at", "last_error", "updated_at"])
                return {"status": "retry", "conflict": False, "next_attempt": job.attempt}
            job.state = OutboundJob.STATE_FAILED
            job.last_error = error_code or ""
            job.save(update_fields=["state", "last_error", "updated_at"])
            Issue.objects.create(
                kind=Issue.KIND_SEND_FAILED,
                bot=bot,
                command_id=job.id,
                notice_code=job.notice.short_code if job.notice_id else "",
                detail=f"重试 {job.attempt} 次后仍失败，进入异常列表",
            )
            return {"status": job.state, "conflict": False}

        job.state = OutboundJob.STATE_UNKNOWN
        job.last_error = error_code or ""
        job.save(update_fields=["state", "last_error", "updated_at"])
        Issue.objects.create(
            kind=Issue.KIND_UNKNOWN_RESULT,
            bot=bot,
            command_id=job.id,
            notice_code=job.notice.short_code if job.notice_id else "",
            detail="发送结果不确定，等待人工核对，禁止自动补发",
        )
        return {"status": job.state, "conflict": False}


def sweep_stale_leases() -> int:
    """租约过期且无回报 → unknown 进入人工核对。"""
    now = timezone.now()
    stale = OutboundJob.objects.filter(
        state=OutboundJob.STATE_LEASED, lease_until__lt=now
    )
    count = 0
    for job in stale:
        with transaction.atomic():
            job = OutboundJob.objects.select_for_update().get(pk=job.pk)
            if job.state != OutboundJob.STATE_LEASED or not job.lease_until or job.lease_until >= now:
                continue
            job.state = OutboundJob.STATE_UNKNOWN
            job.last_error = "LEASE_EXPIRED_NO_RESULT"
            job.save(update_fields=["state", "last_error", "updated_at"])
            Issue.objects.get_or_create(
                kind=Issue.KIND_UNKNOWN_RESULT,
                bot=job.bot,
                command_id=job.id,
                defaults={"detail": "租约过期且无结果回报，按结果未知处理"},
            )
            count += 1
    return count


def connection_status(bot) -> dict:
    """心跳连续 45 秒未到标记“连接待检查”。"""
    from django.conf import settings as dj_settings

    session = GatewaySession.objects.filter(bot=bot).order_by("-epoch").first()
    if session is None or session.last_seen_at is None:
        return {"status": "从未连接", "last_seen_at": None, "epoch": None}
    delta = (timezone.now() - session.last_seen_at).total_seconds()
    status = "连接待检查" if delta > dj_settings.HEARTBEAT_STALE_SECONDS else "正常"
    return {
        "status": status,
        "last_seen_at": session.last_seen_at,
        "epoch": session.epoch,
        "paused": bot.paused,
    }


def resolve_issue(issue, resolution: str, actor: str, resend: bool = False):
    """unknown 人工核对：确认已送达可关闭；人工确认未送达后可触发补发（新 dedupe_key，不盲目重发）。"""
    from apps.roster.models import AuditEvent

    with transaction.atomic():
        issue.status = Issue.STATUS_RESOLVED
        issue.resolution = resolution
        issue.resolved_by = actor
        issue.resolved_at = timezone.now()
        issue.save(update_fields=["status", "resolution", "resolved_by", "resolved_at"])
        AuditEvent.objects.create(
            actor=actor,
            action="issue.resolve",
            object_ref=f"{issue.kind}:{issue.id.hex[:8]}",
            summary=resolution,
        )
        if resend and issue.kind in (Issue.KIND_UNKNOWN_RESULT, Issue.KIND_SEND_FAILED) and issue.command_id:
            job = (
                OutboundJob.objects.filter(pk=issue.command_id)
                .select_related("notice", "assignment")
                .first()
            )
            if job and job.assignment_id and job.notice_id and job.notice.status == "active":
                OutboundJob.objects.create(
                    bot=job.bot,
                    notice=job.notice,
                    assignment=job.assignment,
                    revision=job.notice.current_revision,
                    kind=OutboundJob.KIND_INITIAL,
                    dedupe_key=f"initial/{job.assignment_id}/{job.notice.current_revision}/resend-{issue.id}",
                    target_type=job.target_type,
                    target_key=job.target_key,
                    text=job.text,
                    run_at=timezone.now(),
                )
        return issue
