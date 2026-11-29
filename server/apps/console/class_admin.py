"""第 18 批：网站里新建班级（管理员）、给名册里的同学批量开通账号（管理员和本班老师）。

两个表单都用 multipart 提交，不经过新界面 stable-actions 的局部刷新：
开通结果页要整页显示一次性的初始密码，并且不缓存。
"""

from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from apps.console import selectors
from apps.roster.accounts import (
    AccountError,
    AccountReport,
    ClassroomFormError,
    create_class_with_teacher,
    open_student_accounts,
    reset_student_password,
)
from apps.roster.permissions import can_manage_class, is_admin


@login_required
def class_create(request):
    if not is_admin(request.user):
        raise Http404
    error = ""
    values = {"name": "", "prefix": "", "teacher": ""}
    if request.method == "POST":
        values = {key: request.POST.get(key, "").strip() for key in values}
        try:
            classroom = create_class_with_teacher(
                actor=request.user, name=values["name"], prefix=values["prefix"],
                teacher_username=values["teacher"],
            )
        except ClassroomFormError as exc:
            error = str(exc)
        else:
            return redirect(reverse("console-roster", args=[classroom.pk]) + "?created=1")
    return render(request, "console/class_create.html", {
        "error": error, "values": values,
        "back_url": reverse("console-overview"), "back_label": "返回班级",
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
