from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render

from apps.console.campus import visible_rooms
from apps.roster.grouping import change_groups
from apps.roster.models import GroupPlan, Membership
from apps.roster.permissions import can_manage_class


@login_required
def group_page(request, class_id):
    room = get_object_or_404(visible_rooms(request.user), pk=class_id)
    error = ""
    if request.method == "POST":
        try:
            change_groups(request.user, class_id, request.POST)
            return redirect("class-groups", class_id=class_id)
        except ValueError as exc:
            error = str(exc)
    plan = GroupPlan.objects.filter(classroom=room, active=True).first()
    members = list(Membership.objects.filter(classroom=room, active=True).select_related("student"))
    groups = [{"name": name, "members": [m for m in members if m.group_key == name]}
              for name in (plan.names if plan else [])]
    return render(request, "console/groups.html", {
        "classroom": room, "plan": plan, "groups": groups, "members": members, "error": error,
        "manager": can_manage_class(request.user, room),
        "own": next((m for m in members if m.student.web_user_id == request.user.pk), None),
        "unassigned": [m for m in members if not m.group_key],
        "history": GroupPlan.objects.filter(classroom=room, active=False).order_by("-created_at")[:10],
    })
