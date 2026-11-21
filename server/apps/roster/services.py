
from django.core import signing
from django.db import transaction
from django.utils import timezone

from apps.roster.models import (
    AuditEvent,
    BotAccount,
    Classroom,
    ContactBinding,
    Membership,
    RoomBinding,
    Student,
)


class BindCodeError(Exception):
    def __init__(self, code, message):
        self.code = code
        self.message = message
        super().__init__(message)


def create_classroom(name: str, short_prefix: str, timezone_name: str = "Asia/Shanghai") -> Classroom:
    if Classroom.objects.filter(short_prefix=short_prefix).exists():
        raise ValueError("短码前缀已存在")
    return Classroom.objects.create(name=name, short_prefix=short_prefix, timezone=timezone_name)


def create_bind_code(classroom: Classroom, ttl_seconds: int = 600) -> str:
    signer = signing.TimestampSigner(salt="room-bind")
    return signer.sign_object({"op": "bind", "cid": str(classroom.id)})


def verify_bind_code(code: str, classroom: Classroom, max_age: int = 600) -> None:
    signer = signing.TimestampSigner(salt="room-bind")
    try:
        data = signer.unsign_object(code, max_age=max_age)
    except (signing.BadSignature, signing.SignatureExpired) as e:
        raise BindCodeError("BIND_CODE_EXPIRED", "绑定码无效或已过期") from e
    if data.get("op") != "bind" or data.get("cid") != str(classroom.id):
        raise BindCodeError("BIND_CODE_MISMATCH", "绑定码与本班不符")


def bind_room(
    bot: BotAccount,
    room_key: str,
    room_name: str,
    classroom: Classroom,
    actor: str,
    bind_code: str | None = None,
) -> RoomBinding:
    if bind_code:
        verify_bind_code(bind_code, classroom)
    with transaction.atomic():
        if RoomBinding.objects.filter(bot=bot, room_key=room_key, active=True).exists():
            raise BindCodeError("ROOM_OCCUPIED", "该群已被其他班级绑定")
        binding = RoomBinding.objects.create(bot=bot, room_key=room_key, room_name=room_name, classroom=classroom)
        AuditEvent.objects.create(
            actor=actor,
            classroom=classroom,
            action="room.bind",
            object_ref=f"{bot.bot_key}:{room_key}",
            summary=f"绑定群「{room_name}」",
        )
    return binding


def unbind_room(binding: RoomBinding, actor: str) -> None:
    with transaction.atomic():
        binding.active = False
        binding.deactivated_at = timezone.now()
        binding.save(update_fields=["active", "deactivated_at"])
        AuditEvent.objects.create(
            actor=actor,
            classroom=binding.classroom,
            action="room.unbind",
            object_ref=f"{binding.bot.bot_key}:{binding.room_key}",
            summary=f"解绑群「{binding.room_name}」",
        )


def match_room_members(classroom: Classroom, bot: BotAccount, members: list[dict]) -> dict:
    """纯计算：群成员∩好友按群名片完整学号匹配。返回四类结果，不写库。

    members 每项含 contact_key、nickname（群名片）、is_friend。
    """
    roster = {
        m.student.student_no: {"student": m.student, "group_key": m.group_key}
        for m in Membership.objects.filter(classroom=classroom, active=True).select_related("student")
    }
    matched, conflicts, no_friend, missing_in_room = [], [], [], []
    claims: dict[str, list[dict]] = {}
    for m in members:
        nickname = (m.get("nickname") or "").strip()
        for student_no in roster:
            if student_no and student_no in nickname:
                claims.setdefault(student_no, []).append(m)
                break
    for student_no, info in roster.items():
        claimers = claims.get(student_no, [])
        if len(claimers) > 1:
            conflicts.append({
                "student_no": student_no,
                "name": info["student"].name,
                "claimers": [c["contact_key"] for c in claimers],
            })
        elif len(claimers) == 1:
            c = claimers[0]
            entry = {
                "student_no": student_no,
                "name": info["student"].name,
                "student_id": str(info["student"].id),
                "contact_key": c["contact_key"],
                "is_friend": bool(c.get("is_friend")),
            }
            if entry["is_friend"]:
                matched.append(entry)
            else:
                no_friend.append(entry)
        else:
            missing_in_room.append({"student_no": student_no, "name": info["student"].name})
    return {
        "matched": matched,
        "conflicts": conflicts,
        "no_friend": no_friend,
        "missing_in_room": missing_in_room,
    }


def confirm_contact_binding(bot: BotAccount, contact_key: str, student: Student, verified_by: str) -> ContactBinding:
    """人工确认联系人绑定：verified 一对一；异常或失效不自动覆盖。"""
    with transaction.atomic():
        if ContactBinding.objects.filter(
            bot=bot, contact_key=contact_key, status=ContactBinding.STATUS_VERIFIED
        ).exclude(student=student).exists():
            raise ValueError("该联系人已绑定其他学生")
        if ContactBinding.objects.filter(
            bot=bot, student=student, status=ContactBinding.STATUS_VERIFIED
        ).exclude(contact_key=contact_key).exists():
            raise ValueError("该学生已绑定其他联系人")
        binding, _ = ContactBinding.objects.update_or_create(
            bot=bot,
            contact_key=contact_key,
            student=student,
            defaults={
                "status": ContactBinding.STATUS_VERIFIED,
                "verified_at": timezone.now(),
                "verified_by": verified_by,
            },
        )
        AuditEvent.objects.create(
            actor=verified_by,
            classroom=None,
            action="contact.verify",
            object_ref=f"{bot.bot_key}:{contact_key}->{student.student_no}",
            summary="确认联系人身份映射",
        )
    return binding


def mark_contact_conflict(bot: BotAccount, contact_key: str, student: Student, actor: str) -> ContactBinding:
    binding, _ = ContactBinding.objects.update_or_create(
        bot=bot, contact_key=contact_key, student=student,
        defaults={"status": ContactBinding.STATUS_CONFLICT},
    )
    AuditEvent.objects.create(
        actor=actor, action="contact.conflict", object_ref=f"{bot.bot_key}:{contact_key}",
        summary="联系人身份冲突转人工复核",
    )
    return binding
