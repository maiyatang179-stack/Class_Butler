from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render

from apps.console.campus import visible_rooms
from apps.roster import selectors
from apps.roster.models import Membership, Team, TeamMember, TeamPlan
from apps.roster.permissions import can_manage_class
from apps.roster.teams import change_teams


@login_required
def group_page(request, class_id):
    room = get_object_or_404(visible_rooms(request.user), pk=class_id)
    error = ""
    if request.method == "POST":
        try:
            change_teams(request.user, class_id, request.POST)
            return redirect("class-groups", class_id=class_id)
        except ValueError as exc:
            error = str(exc)
    plan = selectors.active_class_plan(room)
    members = list(Membership.objects.filter(classroom=room, active=True).select_related("student"))
    teams = list(Team.objects.filter(plan=plan).order_by("sort", "pk")) if plan else []
    member_team = {}
    if plan is not None:
        for row in TeamMember.objects.filter(plan=plan).select_related("team"):
            member_team[row.membership_id] = row.team
    groups = [
        {"name": team.name, "members": [m for m in members if member_team.get(m.pk) == team]}
        for team in teams
    ]
    own = next((m for m in members if m.student.web_user_id == request.user.pk), None)
    for m in members:
        team = member_team.get(m.pk)
        m.current_team_name = team.name if team is not None else ""
    history = []
    for old in TeamPlan.objects.filter(classroom=room, active=False).order_by("-created_at")[:10]:
        rows = [
            (row.team.name, row.membership.student.name)
            for row in TeamMember.objects.filter(plan=old).select_related("team", "membership__student")
        ]
        history.append({"plan": old, "teams": [t.name for t in Team.objects.filter(plan=old).order_by("sort", "pk")], "rows": rows})
    return render(request, "console/groups.html", {
        "classroom": room, "plan": plan, "groups": groups, "members": members, "error": error,
        "manager": can_manage_class(request.user, room),
        "own": own,
        "own_team": member_team.get(own.pk) if own else None,
        "teams": teams,
        "unassigned": [m for m in members if m.pk not in member_team],
        "history": history,
    })
