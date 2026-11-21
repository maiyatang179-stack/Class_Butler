import secrets
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from apps.delivery.models import GatewaySession, InboxEvent, Issue
from apps.roster import services as roster_services
from apps.roster.models import BotAccount, ContactBinding, RoomBinding


class GatewayApiError(Exception):
    def __init__(self, status: int, code: str, message: str):
        self.status = status
        self.code = code
        self.message = message
        super().__init__(message)


def handle_heartbeat(bot: BotAccount, fingerprint: str, instance_id: str, epoch: int, adapter_mode: str = "") -> dict:
    now = timezone.now()
    if bot.account_fingerprint and fingerprint and fingerprint != bot.account_fingerprint:
        if not bot.paused:
            bot.paused = True
            bot.save(update_fields=["paused"])
        raise GatewayApiError(409, "ACCOUNT_SWITCHED", "登录账号与授权账号不一致，已暂停领单")
    session = GatewaySession.objects.filter(bot=bot, instance_id=instance_id).first()
    if session is None:
        session = GatewaySession.objects.create(
            bot=bot,
            instance_id=instance_id,
            epoch=epoch,
            account_fingerprint=fingerprint,
            lease_token=secrets.token_hex(16),
            adapter_mode=adapter_mode,
        )
    else:
        if epoch < session.epoch:
            raise GatewayApiError(409, "LEASE_STALE", "已有更新的接入实例接管，旧租约失效")
        session.epoch = max(session.epoch, epoch)
        session.account_fingerprint = fingerprint
        session.lease_token = secrets.token_hex(16)
        session.adapter_mode = adapter_mode or session.adapter_mode
    session.last_seen_at = now
    session.lease_until = now + timedelta(seconds=settings.GATEWAY_LEASE_SECONDS)
    session.save()
    return {
        "server_time": now.isoformat(),
        "lease_until": session.lease_until.isoformat(),
        "lease_token": session.lease_token,
        "epoch": session.epoch,
        "paused": bot.paused,
    }


def accept_event(bot: BotAccount, payload: dict) -> tuple[int, dict]:
    existing = InboxEvent.objects.filter(
        bot=bot,
        conversation_key=payload["conversation_key"],
        source_message_id=payload["source_message_id"],
    ).first()
    if existing is not None:
        same = existing.text == payload["text"] and existing.sender_key == payload["sender_key"]
        if not same:
            Issue.objects.get_or_create(
                kind=Issue.KIND_EVENT_CONFLICT,
                bot=bot,
                event_id=existing.id,
                defaults={
                    "detail": f"来源消息 {payload['source_message_id']} 与首次上报内容不一致，保留原事件",
                },
            )
            return 200, {"event_id": str(existing.id), "status": existing.status, "conflict": True}
        return 200, {"event_id": str(existing.id), "status": existing.status}
    event = InboxEvent.objects.create(
        bot=bot,
        source_message_id=payload["source_message_id"],
        conversation_key=payload["conversation_key"],
        sender_key=payload["sender_key"],
        chat_type=payload["chat_type"],
        mentioned_bot=payload["mentioned_bot"],
        text=payload["text"],
        payload=payload,
    )
    return 202, {"event_id": str(event.id), "status": event.status}


def accept_roster_snapshot(bot: BotAccount, room_key: str, members: list[dict]) -> dict:
    binding = (
        RoomBinding.objects.filter(bot=bot, room_key=room_key, active=True).select_related("classroom").first()
    )
    if binding is None:
        raise GatewayApiError(422, "ROOM_NOT_BOUND", "该群未绑定到任何班级")
    result = roster_services.match_room_members(binding.classroom, bot, members)
    for m in result["matched"]:
        student = roster_services.Student.objects.get(pk=m["student_id"])
        ContactBinding.objects.get_or_create(
            bot=bot,
            contact_key=m["contact_key"],
            student=student,
            defaults={"status": ContactBinding.STATUS_PENDING},
        )
    for c in result["conflicts"]:
        Issue.objects.get_or_create(
            kind=Issue.KIND_MATCH_CONFLICT,
            bot=bot,
            notice_code="",
            defaults={
                "detail": f"两名群名片声称同学号 {c['student_no']}（{c['name']}），转人工复核",
                "classroom_id": binding.classroom_id,
            },
        )
    for nf in result["no_friend"]:
        Issue.objects.get_or_create(
            kind=Issue.KIND_NO_FRIEND,
            bot=bot,
            defaults={
                "detail": f"学生 {nf['name']}（{nf['student_no']}）尚未添加好友，计入应收数",
                "classroom_id": binding.classroom_id,
            },
        )
    result["classroom_id"] = str(binding.classroom_id)
    result["classroom_name"] = binding.classroom.name
    return result
