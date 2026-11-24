from apps.chat.selectors import assistant_summary
from apps.console.campus import conversations
from apps.roster.permissions import manages_any_class


def workspace(request):
    if not request.user.is_authenticated:
        return {}
    name = request.resolver_match.url_name if request.resolver_match else ""
    section = "tasks" if name in ("my-tasks", "task-receipt") else "classes"
    if name in ("chat-list", "class-chat", "chat-confirm", "assistant-inbox"):
        section = "chat"
    if name == "assistant-chat":
        section = "assistant"
    managed = manages_any_class(request.user)
    return {
        "workspace_section": section,
        "workspace_label": {"tasks": "我的待办", "classes": "班级", "chat": "消息", "assistant": "助手"}[section],
        "workspace_rooms": conversations(request.user) if section in ("chat", "assistant") else [],
        "workspace_assistant": assistant_summary(request.user) if section in ("chat", "assistant") else None,
        "nav_can_manage": managed,
        "nav_is_student_view": not managed,
    }
