def workspace(request):
    if not request.user.is_authenticated:
        return {}
    from apps.console.campus import conversations
    name = request.resolver_match.url_name if request.resolver_match else ""
    section = "tasks" if name in ("my-tasks", "task-receipt") else "classes"
    if name in ("chat-list", "class-chat", "chat-confirm"):
        section = "chat"
    return {
        "workspace_section": section,
        "workspace_label": {"tasks": "我的待办", "classes": "班级管理", "chat": "班级群聊"}[section],
        "workspace_rooms": conversations(request.user),
    }
