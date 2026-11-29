from django.urls import path

from apps.console import (
    ai_settings,
    assistant_window,
    campus,
    class_admin,
    groups,
    reminders,
    ui_serve,
    views,
)

urlpatterns = [
    path("ui/<str:name>", ui_serve.ui_asset, name="ui-asset"),
    path("classes/<uuid:class_id>/groups/", groups.group_page, name="class-groups"),
    path("settings/ai/", ai_settings.settings_page, name="ai-settings"),
    path("settings/ai/models/", ai_settings.model_list, name="ai-model-list"),
    path("service-worker.js", reminders.service_worker, name="service-worker"),
    path("tasks/push/", reminders.subscription, name="push-subscription"),
    path("tasks/", campus.tasks, name="my-tasks"),
    path("tasks/<uuid:pk>/receipt/", campus.receipt, name="task-receipt"),
    path("tasks/<uuid:pk>/teacher-ack/", campus.teacher_ack, name="teacher-ack"),
    path("tasks/<uuid:pk>/team/", campus.task_team, name="task-team"),
    path("tasks/team-fill/<uuid:notice_id>/", campus.team_fill, name="task-team-fill"),
    path("chats/", campus.rooms, name="chat-list"),
    path("messages/assistant/", campus.assistant_inbox, name="assistant-inbox"),
    path("assistant/", assistant_window.assistant_chat, name="assistant-chat"),

    path("my-classes/", campus.my_classes, name="my-classes"),
    path("chats/<uuid:class_id>/", campus.chat, name="class-chat"),

    path("", views.login_view, name="console-login"),
    path("logout/", views.logout_view, name="console-logout"),
    path("classes/", views.overview, name="console-overview"),
    path("classes/<uuid:class_id>/roster/", views.roster_page, name="console-roster"),
    path("classes/<uuid:class_id>/roster/import/", views.roster_import, name="console-roster-import"),
    path("classes/<uuid:class_id>/roster/accounts/", class_admin.open_accounts, name="console-open-accounts"),
    path("classes/<uuid:class_id>/roster/accounts/<uuid:student_id>/reset/", class_admin.reset_password,
         name="console-reset-password"),
    path("classes/new/", class_admin.class_create, name="console-class-create"),
    path("classes/dept/<str:key>/", class_admin.department_page, name="console-department"),
    path("classes/<uuid:class_id>/settings/", class_admin.class_settings, name="console-class-settings"),
    path("classes/<uuid:class_id>/notices/", views.notices_list, name="console-notices"),
    path("classes/<uuid:class_id>/notices/<str:code>/", views.notice_detail, name="console-notice-detail"),
    path("classes/<uuid:class_id>/notices/<str:code>/actions/", views.notice_action, name="console-notice-action"),
    path("classes/<uuid:class_id>/notices/<str:code>/manual-mark/", views.manual_mark, name="console-manual-mark"),
]
