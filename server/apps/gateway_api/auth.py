import hashlib


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str):
        self.status = status
        self.code = code
        self.message = message
        super().__init__(message)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def authenticate(request):
    """机器令牌鉴权：每实例独立、可撤销轮换（token_hash 校验）。"""
    from apps.roster.models import BotAccount

    header = request.headers.get("Authorization", "")
    token = header[7:].strip() if header.startswith("Bearer ") else ""
    if not token:
        raise ApiError(401, "TOKEN_INVALID", "缺少机器令牌")
    bot = BotAccount.objects.filter(token_hash=hash_token(token)).first()
    if bot is None:
        raise ApiError(401, "TOKEN_INVALID", "机器令牌无效或已撤销")
    return bot


def ensure_bot_matches(bot, payload_bot_key: str) -> None:
    if payload_bot_key and payload_bot_key != bot.bot_key:
        raise ApiError(401, "BOT_MISMATCH", "载荷 bot_key 与授权账号不符")
