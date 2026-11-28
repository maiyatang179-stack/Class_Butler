"""班务助手私聊的只读查询：消息页置顶行的摘要与未读数。"""

from dataclasses import dataclass

from apps.chat.models import DirectMessage
from apps.roster.models import Membership


@dataclass
class AssistantSummary:
    latest_text: str
    latest_at: object
    unread: int


def assistant_summary(user) -> AssistantSummary | None:
    """有班籍用户返回助手摘要；纯老师/学委（无 Membership）返回 None。"""
    has_membership = Membership.objects.filter(
        student__web_user=user, active=True
    ).exists()
    if not has_membership:
        return None
    latest = (
        DirectMessage.objects.filter(recipient=user)
        .order_by("-created_at")
        .values_list("text", "created_at")[:1]
    )
    latest_text, latest_at = (latest[0] if latest else ("", None))
    unread = DirectMessage.objects.filter(recipient=user, read_at__isnull=True).count()
    return AssistantSummary(latest_text=latest_text, latest_at=latest_at, unread=unread)
