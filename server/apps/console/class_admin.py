"""第 18 批：网站里新建班级（管理员）、给名册里的同学批量开通账号（管理员和本班老师）。
第 19 批：管理员的班级总览改成“院系 → 班级（按年级分组）”两级；新建/修改班级可填院系、专业、年级。

建班、开通、重置等表单都用 multipart 提交，不经过新界面 stable-actions 的局部刷新：
开通结果页要整页显示一次性的初始密码，并且不缓存。
"""

import uuid
from collections import OrderedDict

from django.contrib.auth.decorators import login_required
from django.db.models import Count, Q
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.console import selectors
from apps.roster.accounts import (
    AccountError,
    AccountReport,
    ClassroomFormError,
    create_class_with_teacher,
    open_student_accounts,
    reset_student_password,
    teacher_candidates,
    update_class_placement,
)
from apps.roster.models import Classroom, Department
from apps.roster.permissions import can_manage_class, is_admin

UNASSIGNED = "none"


def _with_open_tasks(classes):
    return classes.annotate(open_tasks=Count("assignment", filter=Q(
        assignment__done_at__isnull=True, assignment__revoked_at__isnull=True, assignment__notice__status="active",
    )))


def _is_uuid(value: str) -> bool:
    try:
        uuid.UUID(str(value))
    except ValueError:
        return False
    return True


def _placement_choices() -> dict:
    """新建/修改班级表单的输入提示：已有的院系、专业、年级，再补上近 5 届年级。"""
    grades = set(Classroom.objects.exclude(grade="").values_list("grade", flat=True))
    year = timezone.localdate().year
    grades.update(f"{y}级" for y in range(year - 4, year + 1))
    return {
        "departments": list(Department.objects.values_list("name", flat=True)),
        "majors": sorted(set(Classroom.objects.exclude(major="").values_list("major", flat=True))),
        "grades": sorted(grades, key=_grade_sort_key),
    }


def _grade_sort_key(grade: str):
    """“2025级”“2024级”按年份倒序排在前面，其他写法（如“大一”）按文字排在后面。"""
    digits = "".join(ch for ch in grade if ch.isdigit())
    return (0, -int(digits), "") if len(digits) == 4 else (1, 0, grade)


def class_parent_url(user, classroom) -> str:
    """名册、设置等页面的“返回”：管理员回到这个班所在的院系页，其他人回班级总览。"""
    if is_admin(user):
        key = str(classroom.department_id) if classroom.department_id else UNASSIGNED
        return reverse("console-department", args=[key])
    return reverse("console-overview")


def departments_home(request):
    """管理员的班级总览第一级：院系列表（班级数、未完成待办数），外加“未分院系”。"""
    classes = list(_with_open_tasks(Classroom.objects.all()))
    rows = OrderedDict(
        (str(d.pk), {"key": str(d.pk), "name": d.name, "classes": 0, "open_tasks": 0})
        for d in Department.objects.all()
    )
    unassigned = {"key": UNASSIGNED, "name": "未分院系", "classes": 0, "open_tasks": 0}
    for classroom in classes:
        row = rows.get(str(classroom.department_id)) if classroom.department_id else unassigned
        row["classes"] += 1
        row["open_tasks"] += classroom.open_tasks
    # 没有班级的院系（班级都挪走了或名字打错）不显示，免得列表里留一堆“0 个班级”
    departments = [row for row in rows.values() if row["classes"]]
    if unassigned["classes"]:
        departments.append(unassigned)
    return render(request, "console/departments.html", {
        "departments": departments,
        "total_classes": len(classes),
        "total_open": sum(c.open_tasks for c in classes),
    })


@login_required
def department_page(request, key):
    """管理员的班级总览第二级：某个院系的班级，按年级分组，可按专业筛选、按名称搜索。"""
    if not is_admin(request.user):
        raise Http404
    if key == UNASSIGNED:
        department = None
        classes = Classroom.objects.filter(department__isnull=True)
    else:
        if not _is_uuid(key):
            raise Http404
        department = Department.objects.filter(pk=key).first()
        if department is None:
            raise Http404
        classes = Classroom.objects.filter(department=department)
    majors = sorted(set(classes.exclude(major="").values_list("major", flat=True)))
    major = request.GET.get("major", "")
    if major not in majors:
        major = ""
    query = request.GET.get("q", "").strip()[:64]
    if major:
        classes = classes.filter(major=major)
    if query:
        classes = classes.filter(name__icontains=query)
    ordered = sorted(_with_open_tasks(classes),
                     key=lambda c: (c.grade == "", _grade_sort_key(c.grade), c.major, c.name))
    groups = OrderedDict()
    for classroom in ordered:
        groups.setdefault(classroom.grade or "未填年级", []).append(classroom)
    return render(request, "console/department_classes.html", {
        "department": department, "department_name": department.name if department else "未分院系",
        "key": key, "groups": groups, "majors": majors, "major": major, "query": query,
        "class_count": len(ordered), "saved": request.GET.get("saved") == "1",
        "back_url": reverse("console-overview"), "back_label": "返回院系",
    })


@login_required
def class_create(request):
    if not is_admin(request.user):
        raise Http404
    error = ""
    keys = ("name", "prefix", "teacher", "department", "major", "grade")
    values = {key: "" for key in keys}
    preset = request.GET.get("department", "")
    if _is_uuid(preset):
        values["department"] = Department.objects.filter(pk=preset).values_list("name", flat=True).first() or ""
    if request.method == "POST":
        values = {key: request.POST.get(key, "").strip() for key in keys}
        try:
            classroom = create_class_with_teacher(
                actor=request.user, name=values["name"], prefix=values["prefix"],
                teacher_id=values["teacher"], department_name=values["department"],
                major=values["major"], grade=values["grade"],
            )
        except ClassroomFormError as exc:
            error = str(exc)
        else:
            return redirect(reverse("console-roster", args=[classroom.pk]) + "?created=1")
    return render(request, "console/class_create.html", {
        "error": error, "values": values, "teachers": teacher_candidates(), **_placement_choices(),
        "back_url": reverse("console-overview"), "back_label": "返回班级",
    })


@login_required
def class_settings(request, class_id):
    """管理员修改班级名称和归属（院系、专业、年级）。编号前缀不能改。"""
    if not is_admin(request.user):
        raise Http404
    classroom = selectors.get_authorized_class(request.user, class_id)
    error = ""
    values = {"name": classroom.name, "department": classroom.department.name if classroom.department else "",
              "major": classroom.major, "grade": classroom.grade}
    if request.method == "POST":
        values = {key: request.POST.get(key, "").strip() for key in values}
        try:
            update_class_placement(actor=request.user, classroom=classroom, name=values["name"],
                                   department_name=values["department"], major=values["major"],
                                   grade=values["grade"])
        except ClassroomFormError as exc:
            error = str(exc)
        else:
            return redirect(class_parent_url(request.user, classroom) + "?saved=1")
    return render(request, "console/class_settings.html", {
        "classroom": classroom, "error": error, "values": values, **_placement_choices(),
        "back_url": class_parent_url(request.user, classroom), "back_label": "返回院系",
    })


@login_required
@require_POST
def open_accounts(request, class_id):
    classroom = selectors.get_authorized_class(request.user, class_id)
    if not can_manage_class(request.user, classroom):
        raise Http404
    try:
        report = open_student_accounts(actor=request.user, classroom=classroom)
    except AccountError as exc:
        return _accounts_page(request, classroom, AccountReport(), error=str(exc))
    return _accounts_page(request, classroom, report)


@login_required
@require_POST
def reset_password(request, class_id, student_id):
    classroom = selectors.get_authorized_class(request.user, class_id)
    if not can_manage_class(request.user, classroom):
        raise Http404
    try:
        account = reset_student_password(actor=request.user, classroom=classroom, student_id=student_id)
    except AccountError as exc:
        return _accounts_page(request, classroom, AccountReport(), error=str(exc), mode="reset")
    return _accounts_page(request, classroom, AccountReport(opened=[account]), mode="reset")


def _accounts_page(request, classroom, report, error="", mode="open"):
    response = render(request, "console/accounts_opened.html", {
        "classroom": classroom, "report": report, "error": error, "mode": mode,
        "back_url": reverse("console-roster", args=[classroom.pk]), "back_label": "返回名册",
    })
    # 初始密码只显示这一次：浏览器和代理都不要缓存这页
    response["Cache-Control"] = "no-store"
    response["Pragma"] = "no-cache"
    return response
