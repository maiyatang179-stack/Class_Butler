"""班务助手的个人偏好：深度思考开关（第 10 批）。

开关打开时助手用 AI 分析通知（一句话多件事拆开逐件确认），
关闭时只用内置规则。console 通过本模块判断 AI 可用性，
不直接 import interpretation。
"""

from apps.chat.models import AssistantPreference
from apps.interpretation.configuration import active_configuration


def deep_thinking_enabled(user) -> bool:
    """读取用户的深度思考开关；没有偏好记录时视为开（默认开）。

    读路径不创建记录：仅浏览页面或发消息不写 AssistantPreference。
    """
    value = (
        AssistantPreference.objects.filter(user=user)
        .values_list("deep_thinking", flat=True)
        .first()
    )
    return True if value is None else value


def set_deep_thinking(user, on: bool) -> None:
    """设置深度思考开关；首次切换时才创建偏好记录，之后原地更新。"""
    AssistantPreference.objects.update_or_create(
        user=user, defaults={"deep_thinking": bool(on)}
    )


def ai_available() -> bool:
    """判断管理员是否已在 AI 设置里配置好可用的模型服务。"""
    return active_configuration().ready
