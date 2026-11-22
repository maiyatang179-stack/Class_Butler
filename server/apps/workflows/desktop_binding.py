"""本机受信任桌面入口。绑定身份只取自已经登录的微信客户端。"""
import hashlib
import re
from secrets import token_urlsafe

from django.db import transaction

from apps.roster.models import BotAccount, ClassRole, Classroom, RoomBinding
from apps.roster.services import bind_room


@transaction.atomic
def bind_selected(account, available, selected, publishers=None):
    if not account or not selected or any(key not in available for key in selected):
        raise ValueError("请刷新群列表并选择要绑定的群。")
    if any(not re.fullmatch(r"[0-9]+@chatroom", key) for key in selected):
        raise ValueError("群标识无效，请刷新。")
    existing = list(BotAccount.objects.select_for_update().filter(account_fingerprint=account))
    if len(existing) > 1:
        raise ValueError("后台中同一微信身份关联了多个机器人，请先核对。")
    key = "desktop_" + hashlib.sha256(account.encode()).hexdigest()[:24]
    if existing and existing[0].bot_key != key:
        raise ValueError("该账号已在另一网关登记。为避免覆盖现有凭据，请使用该网关或更换测试号。")
    token = token_urlsafe(40)
    bot, _ = BotAccount.objects.get_or_create(bot_key=key, defaults={"account_fingerprint": account})
    if bot.paused or bot.account_fingerprint != account:
        raise ValueError("该账号已暂停或身份不匹配，请核对后台记录。")
    bot.token_hash = hashlib.sha256(token.encode()).hexdigest()
    bot.save(update_fields=["token_hash"])
    names = []
    for room, class_id in selected.items():
        binding = RoomBinding.objects.filter(bot=bot, room_key=room, active=True).select_related("classroom").first()
        if binding:
            if class_id and str(binding.classroom_id) != class_id:
                raise ValueError("该群已绑定其他班级，请先在后台核对。")
            classroom = binding.classroom
        elif class_id:
            classroom = Classroom.objects.get(pk=class_id)
        else:
            # 短码与学生回执支持的 2–4 位大写字母格式保持一致。
            from secrets import choice
            from string import ascii_uppercase

            prefix = "".join(choice(ascii_uppercase) for _ in range(4))
            while Classroom.objects.filter(short_prefix=prefix).exists():
                prefix = "".join(choice(ascii_uppercase) for _ in range(4))
            classroom = Classroom.objects.create(name=available[room][:128], short_prefix=prefix)
        if not binding:
            bind_room(bot, room, available[room][:255], classroom, actor="desktop")
        for sender in (publishers or {}).get(room, []):
            ClassRole.objects.get_or_create(classroom=classroom, bot=bot, sender_key=sender,
                                            defaults={"role": ClassRole.ROLE_PUBLISHER})
        names.append(classroom.name)
    return bot.bot_key, token, names
