"""把 GroupPlan/GroupChoice/Membership.group_key 数据复制到 TeamPlan/Team/TeamMember。

反向迁移为 noop：旧结构随后即删除，回滚依赖 db.before-06a.sqlite3 备份。
复制规则（6A REQ-A-02）：
- 每个 GroupPlan 生成一个 TeamPlan(scope=class)，title/mode/active/created_at/closed_at 照搬；
  names 里的每个名字按原顺序生成 Team（sort=下标）。
- 每条 GroupChoice 生成一条 TeamMember；Team 或 Membership 缺失时跳过。
- active 方案里 group_key 非空、在 names 里、且没有对应 GroupChoice 的 Membership 补一条 TeamMember。
- NoticeRevision.group_plan 非空的按新旧方案对应关系复制到 team_plan。
"""

from django.db import migrations


def copy_group_data(apps, schema_editor):
    GroupPlan = apps.get_model("roster", "GroupPlan")
    GroupChoice = apps.get_model("roster", "GroupChoice")
    Membership = apps.get_model("roster", "Membership")
    TeamPlan = apps.get_model("roster", "TeamPlan")
    Team = apps.get_model("roster", "Team")
    TeamMember = apps.get_model("roster", "TeamMember")
    NoticeRevision = apps.get_model("notices", "NoticeRevision")

    plan_map = {}
    team_map = {}
    for plan in GroupPlan.objects.all():
        new_plan = TeamPlan.objects.create(
            classroom_id=plan.classroom_id,
            scope="class",
            title=plan.title,
            mode=plan.mode,
            active=plan.active,
            created_at=plan.created_at,
            closed_at=plan.closed_at,
        )
        plan_map[plan.pk] = new_plan.pk
        for index, name in enumerate(plan.names or []):
            team_map[(new_plan.pk, name)] = Team.objects.create(
                plan=new_plan, name=name, sort=index
            )

    for choice in GroupChoice.objects.select_related("plan"):
        new_plan_id = plan_map.get(choice.plan_id)
        team = team_map.get((new_plan_id, choice.group_name))
        membership = Membership.objects.filter(
            classroom_id=choice.plan.classroom_id,
            student_id=choice.student_id,
            active=True,
        ).first()
        if team is None or membership is None:
            continue
        TeamMember.objects.get_or_create(
            plan_id=new_plan_id, membership=membership, defaults={"team": team}
        )

    for plan in GroupPlan.objects.filter(active=True):
        new_plan_id = plan_map.get(plan.pk)
        names = set(plan.names or [])
        for membership in Membership.objects.filter(
            classroom_id=plan.classroom_id, active=True
        ).exclude(group_key=""):
            if membership.group_key not in names:
                continue
            if GroupChoice.objects.filter(plan=plan, student_id=membership.student_id).exists():
                continue
            team = team_map.get((new_plan_id, membership.group_key))
            if team is None:
                continue
            TeamMember.objects.get_or_create(
                plan_id=new_plan_id, membership=membership, defaults={"team": team}
            )

    for revision in NoticeRevision.objects.exclude(group_plan=None):
        new_plan_id = plan_map.get(revision.group_plan_id)
        if new_plan_id is None:
            continue
        revision.team_plan_id = new_plan_id
        revision.save(update_fields=["team_plan"])


class Migration(migrations.Migration):

    dependencies = [
        ("roster", "0006_team_teamplan_teammember_team_plan_and_more"),
        ("notices", "0009_noticerevision_team_plan"),
    ]

    operations = [
        migrations.RunPython(copy_group_data, migrations.RunPython.noop),
    ]
