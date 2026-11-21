import csv
import io

REQUIRED_HEADER = ["student_no", "name", "group_key"]


class RosterFormatError(Exception):
    pass


def parse_roster_csv(content: str, known_groups: list[str] | None = None) -> dict:
    """两段式导入的 preview 阶段：逐行校验，不落库。"""
    try:
        text = content.lstrip("\ufeff")
        reader = csv.reader(io.StringIO(text))
        rows = list(reader)
    except csv.Error as e:
        raise RosterFormatError(f"CSV 格式错误：{e}") from e
    if not rows:
        raise RosterFormatError("CSV 为空")
    header = [c.strip() for c in rows[0]]
    if header != REQUIRED_HEADER:
        raise RosterFormatError(f"首行必须为 {','.join(REQUIRED_HEADER)}，实际为 {','.join(header)}")

    seen: dict[str, int] = {}
    parsed: list[dict] = []
    errors: list[dict] = []
    for idx, raw in enumerate(rows[1:], start=2):
        if not any(cell.strip() for cell in raw):
            continue
        if len(raw) != len(REQUIRED_HEADER):
            errors.append({"line": idx, "problem": f"列数应为 {len(REQUIRED_HEADER)}，实际 {len(raw)}"})
            continue
        student_no, name, group_key = (c.strip() for c in raw)
        if not student_no:
            errors.append({"line": idx, "problem": "学号为空"})
            continue
        if student_no in seen:
            errors.append({"line": idx, "problem": f"学号 {student_no} 与第 {seen[student_no]} 行重复"})
            continue
        if known_groups is not None and group_key and group_key not in known_groups:
            errors.append({"line": idx, "problem": f"未知小组「{group_key}」"})
            continue
        seen[student_no] = idx
        parsed.append({"line": idx, "student_no": student_no, "name": name, "group_key": group_key})
    return {"rows": parsed, "errors": errors}


def commit_roster(classroom, rows: list[dict]):
    """commit 阶段：确认提交。学号全局唯一，跨班复用同一 Student 实体。"""
    from django.db import transaction

    from apps.roster.models import Membership, Student

    with transaction.atomic():
        for row in rows:
            student, _ = Student.objects.get_or_create(
                student_no=row["student_no"], defaults={"name": row["name"]}
            )
            if student.name != row["name"]:
                student.name = row["name"]
                student.save(update_fields=["name"])
            Membership.objects.update_or_create(
                classroom=classroom,
                student=student,
                defaults={"group_key": row["group_key"], "active": True},
            )
    return len(rows)
