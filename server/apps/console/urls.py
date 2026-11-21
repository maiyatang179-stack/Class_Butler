from django.urls import path

from apps.console import views

urlpatterns = [
    path("", views.login_view, name="console-login"),
    path("logout/", views.logout_view, name="console-logout"),
    path("classes/", views.overview, name="console-overview"),
    path("classes/<uuid:class_id>/roster/", views.roster_page, name="console-roster"),
    path("classes/<uuid:class_id>/roster/import/", views.roster_import, name="console-roster-import"),
    path("classes/<uuid:class_id>/roster/bind/", views.room_bind, name="console-room-bind"),
    path("classes/<uuid:class_id>/roster/unbind/<uuid:binding_id>/", views.room_unbind, name="console-room-unbind"),
    path("classes/<uuid:class_id>/roster/contact-verify/", views.contact_verify, name="console-contact-verify"),
    path("classes/<uuid:class_id>/notices/", views.notices_list, name="console-notices"),
    path("classes/<uuid:class_id>/notices/<str:code>/", views.notice_detail, name="console-notice-detail"),
    path("classes/<uuid:class_id>/notices/<str:code>/actions/", views.notice_action, name="console-notice-action"),
    path("classes/<uuid:class_id>/notices/<str:code>/manual-mark/", views.manual_mark, name="console-manual-mark"),
    path("classes/<uuid:class_id>/exceptions/", views.exceptions_page, name="console-exceptions"),
    path("classes/<uuid:class_id>/exceptions/<uuid:issue_id>/resolve/", views.issue_resolve, name="console-issue-resolve"),
]
