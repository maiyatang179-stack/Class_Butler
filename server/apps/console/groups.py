from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from apps.console.campus import visible_rooms
from apps.roster import selectors
from apps.roster.models import Membership, Team, TeamMember, TeamPlan
from apps.roster.permissions import can_manage_class, manages_any_class
from apps.roster.teams import change_teams, ordered_teams

_FROM_VALUES = ("chat", "classes")


def _from_value(request) -> str:
    """进入来源：只认 chat / classes，其他一律当作没传（按 classes 处理）。"""
    value = request.GET.get("from", "")
    return value if value in _FROM_VALUES else ""


def _back_url(user, room, from_value) -> str:
    if from_value == "chat":
        return reverse("class-chat", args=[room.pk])
    # 与左侧导航“班级”同源：nav_is_student_view = not manages_any_class。
    # 学委有 ClassRole（能发布催办），导航“班级”指向班级总览，返回也应回总览。
    if manages_any_class(user):
        return reverse("console-overview")
    return reverse("my-classes")


@login_required
def group_page(request, class_id):
    room = get_object_or_404(visible_rooms(request.user), pk=class_id)
    from_value = _from_value(request)
    error = ""
    if request.method == "POST":
        try:
            change_teams(request.user, class_id, request.POST)
        except ValueError as exc:
            error = str(exc)
        else:
            target = reverse("class-groups", args=[class_id])
            if from_value:
                target += f"?from={from_value}"
            return redirect(target)
    plan = selectors.active_class_plan(room)
    members = list(Membership.objects.filter(classroom=room, active=True).select_related("student"))
    teams = ordered_teams(Team.objects.filter(plan=plan)) if plan else []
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
    own_team_members = []
    if own is not None and own.pk in member_team:
        own_team_members = [m.student.name for m in members if member_team.get(m.pk) == member_team[own.pk]]
    history = []
    for old in TeamPlan.objects.filter(classroom=room, active=False).order_by("-created_at")[:10]:
        rows = [
            (row.team.name, row.membership.student.name)
            for row in TeamMember.objects.filter(plan=old).select_related("team", "membership__student")
        ]
        history.append({"plan": old, "teams": [t.name for t in ordered_teams(Team.objects.filter(plan=old))], "rows": rows})
    return render(request, "console/groups.html", {
        "classroom": room, "plan": plan, "groups": groups, "members": members, "error": error,
        "manager": can_manage_class(request.user, room),
        "own": own,
        "own_team": member_team.get(own.pk) if own else None,
        "own_team_members": own_team_members,
        "assigned_count": len(members) - len([m for m in members if m.pk not in member_team]),
        "teams": teams,
        "unassigned": [m for m in members if m.pk not in member_team],
        "history": history,
        "back_url": _back_url(request.user, room, from_value),
    })
