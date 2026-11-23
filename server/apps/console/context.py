def workspace(request):
    if not request.user.is_authenticated:
        return {}
    from apps.console.campus import conversations
    from apps.roster.permissions import managed_class_ids
    name = request.resolver_match.url_name if request.resolver_match else ""
    section = "tasks" if name in ("my-tasks", "task-receipt") else "classes"
    if name in ("chat-list", "class-chat", "chat-confirm"):
        section = "chat"
    managed = bool(managed_class_ids(request.user))
    return {
        "workspace_section": section,
        "workspace_label": {"tasks": "我的待办", "classes": "班级", "chat": "消息"}[section],
        "workspace_rooms": conversations(request.user),
        "nav_can_manage": managed,
        "nav_is_admin": request.user.is_superuser,
        "nav_is_student_view": not managed,
    }
