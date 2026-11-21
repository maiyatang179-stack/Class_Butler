from django.urls import path

from apps.gateway_api import views

urlpatterns = [
    path("heartbeat", views.heartbeat, name="gateway-heartbeat"),
    path("events", views.events, name="gateway-events"),
    path("roster-snapshots", views.roster_snapshots, name="gateway-roster-snapshots"),
    path("commands/claim", views.commands_claim, name="gateway-commands-claim"),
    path("commands/<str:command_id>/result", views.command_result, name="gateway-command-result"),
]
