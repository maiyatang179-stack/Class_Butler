from django.utils.functional import SimpleLazyObject

from apps.chat.selectors import assistant_summary
from apps.console.campus import conversations
from apps.roster.permissions import class_role_labels, is_admin, manages_any_class


def workspace(request):
    if not request.user.is_authenticated:
        return {}
    name = request.resolver_match.url_name if request.resolver_match else ""
    section = "tasks" if name in ("my-tasks", "task-receipt", "task-team") else "classes"
    if name in ("chat-list", "class-chat", "assistant-inbox"):
        section = "chat"
    if name == "assistant-chat":
        section = "assistant"
    managed = manages_any_class(request.user)
    return {
        "workspace_section": section,
        "workspace_label": {"tasks": "我的待办", "classes": "班级", "chat": "消息", "assistant": "助手"}[section],
        "workspace_rooms": conversations(request.user) if section == "chat" else [],
        "workspace_assistant": assistant_summary(request.user) if section == "chat" else None,
        "nav_can_manage": managed,
        "nav_is_student_view": not managed,
    }


def ui_attributes(request):
    """「光与秩序」界面初始化用的 body 属性数据（只读展示，不参与授权）。

    ui_class_roles 用懒对象：fragment 等不渲染外壳的响应不会触发角色查询。
    """
    user = request.user
    if not user.is_authenticated:
        return {"ui_is_admin": False, "ui_class_roles": ""}
    return {
        "ui_is_admin": is_admin(user),
        "ui_class_roles": SimpleLazyObject(lambda: class_role_labels(user)),
    }
