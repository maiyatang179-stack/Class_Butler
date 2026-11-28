"""console 查询组合：所有查询以授权班级集合为过滤起点，未命中一律 404。"""

from django.db.models import Count, OuterRef, Q, Subquery
from django.http import Http404
from django.utils import timezone

from apps.notices.models import Notice, NoticeRevision
from apps.notices.services import assignment_status, progress_counts
from apps.roster import selectors as roster_selectors
from apps.roster.models import Membership, Team, TeamMember
from apps.roster.permissions import managed_class_ids
from apps.roster.selectors import team_of
from apps.roster.teams import ordered_teams

get_authorized_class = roster_selectors.get_authorized_class
list_authorized_classes = roster_selectors.list_authorized_classes


def overdue_notices_for(user):
    """老师/学委待办：管理班级里已过截止时间且仍有人未完成的通知。"""
    ids = managed_class_ids(user)
    if not ids:
        return []
    now = timezone.now()
    pending_count = Count("assignment", filter=Q(
        assignment__done_at__isnull=True, assignment__revoked_at__isnull=True))
    notices = (Notice.objects.filter(classroom_id__in=ids, status=Notice.STATUS_ACTIVE)
               .annotate(due=Subquery(NoticeRevision.objects.filter(
                   notice=OuterRef("pk"), revision=OuterRef("current_revision")).values("due_at")[:1]),
                   title_text=Subquery(NoticeRevision.objects.filter(
                       notice=OuterRef("pk"), revision=OuterRef("current_revision")).values("title")[:1]),
                   pending=pending_count)
               .filter(due__lt=now, pending__gt=0)
               .select_related("classroom").order_by("due")[:50])
    return [{"classroom": n.classroom, "classroom_id": n.classroom_id,
             "notice": n, "title": n.title_text, "pending": n.pending} for n in notices]


def assignment_team_info(assignment, now=None) -> dict | None:
    """学生待办卡片的组队信息（6B REQ-F-01）：我的小组、组人数、能否选组。

    通知没有关联组队方案时返回 None。方案提前结束（active=False）时
    仍返回信息：closed=True、can_view=True，学生可以进只读页看分组。
    """
    plan = assignment.notice.team_plan
    if plan is None:
        return None
    now = now or timezone.now()
    membership = Membership.objects.filter(
        classroom_id=assignment.classroom_id, student_id=assignment.student_id
    ).first()
    if membership is None:
        return None
    team = team_of(membership, plan)
    info = {"plan": plan, "team": team, "team_count": 0,
            "can_join": False, "has_team": team is not None}
    if team is not None:
        info["team_count"] = TeamMember.objects.filter(team=team).count()
    closed = (
        not plan.active
        or (plan.join_deadline is not None and now >= plan.join_deadline)
    )
    info["closed"] = closed
    info["can_join"] = (
        not closed and plan.scope == "notice" and plan.mode == "self"
    )
    info["can_view"] = plan.scope == "notice" and (info["can_join"] or closed)
    return info


def assignment_team_infos(assignments, now=None) -> dict:
    """assignment_team_info 的批量版：固定几次查询填充整页待办卡片。

    返回 {assignment.pk: info | None}，info 键结构与单条版完全一致；
    无方案或查不到名册的行值为 None（提前结束的方案仍返回信息）。
    """
    infos = {}
    active_plans = {}
    memberships = {}
    for assignment in assignments:
        plan = assignment.notice.team_plan
        if plan is None:
            infos[assignment.pk] = None
            continue
        active_plans[assignment.pk] = plan
        memberships.setdefault(
            (assignment.classroom_id, assignment.student_id), None
        )
    if not memberships:
        return infos
    now = now or timezone.now()
    member_rows = Membership.objects.filter(
        classroom_id__in={key[0] for key in memberships},
        student_id__in={key[1] for key in memberships},
    )
    member_map = {(m.classroom_id, m.student_id): m for m in member_rows}
    member_ids = [m.pk for m in member_map.values()]
    team_rows = (
        TeamMember.objects.filter(
            plan__in={p.pk for p in active_plans.values()},
            membership_id__in=member_ids,
        ).select_related("team") if member_ids else []
    )
    member_team = {(row.plan_id, row.membership_id): row.team for row in team_rows}
    team_ids = {team.pk for team in member_team.values()}
    counts = (
        {
            row["team"]: row["c"]
            for row in TeamMember.objects.filter(team__in=team_ids)
            .values("team").annotate(c=Count("pk"))
        }
        if team_ids else {}
    )
    for assignment in assignments:
        plan = active_plans.get(assignment.pk)
        if plan is None:
            continue
        membership = member_map.get((assignment.classroom_id, assignment.student_id))
        if membership is None:
            infos[assignment.pk] = None
            continue
        team = member_team.get((plan.pk, membership.pk))
        info = {"plan": plan, "team": team, "team_count": 0,
                "can_join": False, "has_team": team is not None}
        if team is not None:
            info["team_count"] = counts.get(team.pk, 0)
        closed = (
            not plan.active
            or (plan.join_deadline is not None and now >= plan.join_deadline)
        )
        info["closed"] = closed
        info["can_join"] = (
            not closed and plan.scope == "notice" and plan.mode == "self"
        )
        info["can_view"] = plan.scope == "notice" and (info["can_join"] or closed)
        infos[assignment.pk] = info
    return infos


def temp_teams_overview(plan) -> list:
    """选组页数据（6B REQ-F-02）：每组的人数、成员名字、是否满员。"""
    teams = []
    for team in ordered_teams(Team.objects.filter(plan=plan)):
        members = list(
            TeamMember.objects.filter(team=team).select_related("membership__student")
        )
        count = len(members)
        teams.append({
            "name": team.name,
            "members": [row.membership.student.name for row in members],
            "count": count,
            "full": plan.team_size is not None and count >= plan.team_size,
        })
    return teams


def task_team_context(assignment, now=None) -> dict | None:
    """本次组队页数据（第 12 批）：我的小组、组员、各组名单、是否截止。

    通知没有关联组队方案时返回 None；已分组学生也能拿到 my_team，
    页面据此展示“我在这组”并提供换组。
    """
    plan = assignment.notice.team_plan
    if plan is None:
        return None
    now = now or timezone.now()
    closed = not plan.active or (
        plan.join_deadline is not None and plan.join_deadline <= now
    )
    membership = Membership.objects.filter(
        classroom_id=assignment.classroom_id, student_id=assignment.student_id
    ).first()
    my_team = team_of(membership, plan) if membership is not None else None
    teams = temp_teams_overview(plan)
    my_team_members = []
    my_team_count = 0
    if my_team is not None:
        row = next((t for t in teams if t["name"] == my_team.name), None)
        my_team_members = row["members"] if row else []
        my_team_count = row["count"] if row else 0
    return {
        "plan": plan, "closed": closed, "my_team": my_team,
        "my_team_members": my_team_members, "my_team_count": my_team_count,
        "teams": teams,
        "can_join": not closed and plan.scope == "notice" and plan.mode == "self",
    }


def team_deadline_notices_for(user):
    """老师/学委待办（6B REQ-F-03）：组队已截止且还有人没分组的通知。"""
    ids = managed_class_ids(user)
    if not ids:
        return []
    now = timezone.now()
    rows = []
    notices = Notice.objects.filter(
        classroom_id__in=ids, status=Notice.STATUS_ACTIVE,
        team_plan__scope="notice", team_plan__active=True,
        team_plan__mode="self", team_plan__join_deadline__lt=now,
    ).select_related("classroom", "team_plan")
    for notice in notices:
        plan = notice.team_plan
        unassigned = Membership.objects.filter(
            classroom=notice.classroom, active=True
        ).exclude(
            pk__in=TeamMember.objects.filter(plan=plan).values("membership")
        ).count()
        if not unassigned:
            continue
        revision = notice.noticerevision_set.filter(revision=notice.current_revision).first()
        rows.append({"notice": notice, "classroom": notice.classroom,
                     "classroom_id": notice.classroom_id,
                     "title": revision.title if revision else notice.short_code,
                     "unassigned": unassigned})
    return rows


def team_fill_target_or_404(user, notice_id):
    """随机分配的目标通知（6B REQ-F-04）：仅本班老师/管理员/学委，且方案仍有效。"""
    notice = Notice.objects.filter(
        pk=notice_id, classroom_id__in=managed_class_ids(user),
        status=Notice.STATUS_ACTIVE,
    ).select_related("team_plan").first()
    if notice is None:
        raise Http404
    plan = notice.team_plan
    if plan is None or not plan.active or plan.scope != "notice":
        raise Http404
    return notice


def class_notices(classroom):
    notices = []
    for notice in Notice.objects.filter(classroom=classroom).order_by("-created_at")[:100]:
        notices.append({"notice": notice, "revision": notice.noticerevision_set.filter(revision=notice.current_revision).first(),
                        "counts": progress_counts(notice)})
    return notices


def notice_or_404(classroom, code: str) -> Notice:
    try:
        return Notice.objects.get(short_code=code, classroom=classroom)
    except Notice.DoesNotExist as e:
        raise Http404 from e


def notice_detail_data(notice) -> dict:
    revisions = list(
        notice.noticerevision_set.order_by("revision").values(
            "revision", "title", "due_at", "remind_at", "revision_reason", "created_at", "details"
        )
    )
    current = next((r for r in revisions if r["revision"] == notice.current_revision), None)

    assignments = [
        {"assignment": a, "status": assignment_status(a)}
        for a in notice.assignment_set.select_related("student").order_by("student__student_no")
    ]
    return {"revisions": revisions, "assignments": assignments, "counts": progress_counts(notice),
            "current": current}
