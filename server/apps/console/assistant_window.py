"""班务助手对话窗口页面：渲染对话流，把表单动作转发给 assistant_flow。

所有按钮都是普通 POST 表单，携带 request_id（UUID）与 CSRF；
同一 request_id 重复提交只生效一次。
"""

import uuid

from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import Http404, HttpResponseBadRequest
from django.shortcuts import redirect, render

from apps.chat.models import AssistantDraft, AssistantRequest, AssistantTurn
from apps.roster.models import Classroom
from apps.roster.permissions import managed_class_ids, manages_any_class
from apps.workflows.assistant_flow import (
    FlowError,
    answer_choice,
    choose_class,
    choose_template,
    confirm,
    confirmation_card,
    discard,
    edit_field,
    handle_text,
    start_or_resume,
)
from apps.workflows.notice_templates import TEMPLATES, field_of, template_buttons

EDITABLE_FIELDS = ("title", "due_at", "location", "materials", "link", "submit_method", "remind_before")
OPEN_STATUSES = (AssistantDraft.STATUS_COLLECTING, AssistantDraft.STATUS_CONFIRMING)


@login_required
def assistant_chat(request):
    """助手对话窗口：只有能管理班级的人能进，其他人 404。"""
    if not manages_any_class(request.user):
        raise Http404
    if request.method == "POST":
        return _post(request)
    return _page(request)


ACTIONS = ("template", "text", "choice", "confirm", "edit", "discard", "class")


def _validate_params(request) -> HttpResponseBadRequest | None:
    """纯参数校验（A-18）：全部通过后才登记请求号，400 不占用 request_id。"""
    action = request.POST.get("action", "")
    if action not in ACTIONS:
        return HttpResponseBadRequest("未知操作")
    if action == "text":
        if not 0 < len(request.POST.get("text", "").strip()) <= 4000:
            return HttpResponseBadRequest("消息长度应为 1 至 4000 字")
    if action == "template" and request.POST.get("key", "") not in TEMPLATES:
        return HttpResponseBadRequest("未知的通知模板")
    if action == "edit" and request.POST.get("field", "") not in EDITABLE_FIELDS:
        return HttpResponseBadRequest("不支持修改这个字段")
    if action == "class":
        raw = request.POST.get("class_id", "").strip()
        try:
            uuid.UUID(raw)
        except ValueError:
            return HttpResponseBadRequest("请选择要切换的班级")
    return None


def _post(request):
    try:
        request_id = uuid.UUID(request.POST.get("request_id", ""))
    except ValueError:
        return HttpResponseBadRequest("请刷新助手页后再操作")
    invalid = _validate_params(request)
    if invalid is not None:
        return invalid
    with transaction.atomic():
        _entry, created = AssistantRequest.objects.get_or_create(
            user=request.user, request_id=request_id
        )
        if not created:
            return redirect("assistant-chat")
        result = None
        try:
            result = _dispatch(request, request.POST.get("action", ""))
        except FlowError as exc:
            _reply_flow_error(request, exc)
        if isinstance(result, HttpResponseBadRequest):
            _entry.delete()
            return result
        if result is not None:
            return result
    return redirect("assistant-chat")


def _dispatch(request, action):
    user = request.user
    if action == "template":
        choose_template(start_or_resume(user), request.POST.get("key", ""))
    elif action == "text":
        handle_text(start_or_resume(user), request.POST.get("text", "").strip())
    elif action == "choice":
        answer_choice(start_or_resume(user), request.POST.get("value", ""))
    elif action == "confirm":
        draft = AssistantDraft.objects.filter(user=user).order_by("-pk").first()
        if draft is None:
            raise Http404
        confirm(draft, user)
    elif action == "edit":
        field = request.POST.get("field", "")
        draft = start_or_resume(user)
        if not _editable_field(draft, field):
            return HttpResponseBadRequest("不支持修改这个字段")
        edit_field(draft, field)
    elif action == "discard":
        discard(start_or_resume(user))
    elif action == "class":
        _switch_class(request)
    return None


def _editable_field(draft, field: str) -> bool:
    """field 必须同时在可修改字段里、在当前模板的字段里。"""
    if field not in EDITABLE_FIELDS:
        return False
    if draft.status != AssistantDraft.STATUS_CONFIRMING:
        return False
    return field in {f.key for f in TEMPLATES[draft.template].fields}


def _switch_class(request):
    raw = request.POST.get("class_id", "").strip()
    if not raw:
        return
    try:
        class_id = uuid.UUID(raw)
    except ValueError:
        raise Http404 from None
    classroom = Classroom.objects.filter(pk=class_id, pk__in=managed_class_ids(request.user)).first()
    if classroom is None:
        raise Http404
    draft = start_or_resume(request.user)
    if draft.template or draft.slots:
        discard(draft)
        draft = start_or_resume(request.user)
    choose_class(draft, classroom)


def _reply_flow_error(request, exc):
    draft = AssistantDraft.objects.filter(user=request.user).order_by("-pk").first()
    if draft:
        AssistantTurn.objects.create(
            draft=draft, role=AssistantTurn.ROLE_ASSISTANT, text=exc.message
        )


def _page(request):
    user = request.user
    draft = (
        AssistantDraft.objects.filter(user=user, status__in=OPEN_STATUSES).order_by("-pk").first()
        or AssistantDraft.objects.filter(user=user).order_by("-pk").first()
    )
    if draft is None:
        draft = start_or_resume(user)
    classes = list(Classroom.objects.filter(pk__in=managed_class_ids(user)).order_by("name", "pk"))
    editable = []
    confirm_turn = None
    published_turn = None
    asking_turn = None
    if draft.status == AssistantDraft.STATUS_CONFIRMING:
        confirm_turn = draft.turns.filter(
            role=AssistantTurn.ROLE_ASSISTANT, kind=AssistantTurn.KIND_CARD
        ).last()
        if confirm_turn is None:
            # B-8 兜底：kind 迁移前的旧草稿没有 card 消息，补发一张确认卡片
            confirm_turn = AssistantTurn.objects.create(
                draft=draft,
                role=AssistantTurn.ROLE_ASSISTANT,
                text=confirmation_card(draft),
                kind=AssistantTurn.KIND_CARD,
            )
        template_fields = {f.key for f in TEMPLATES[draft.template].fields}
        for key in EDITABLE_FIELDS:
            if key in template_fields:
                editable.append((key, field_of(draft.template, key).label))
    if draft.asking:
        asking_turn = draft.turns.filter(
            role=AssistantTurn.ROLE_ASSISTANT, kind=AssistantTurn.KIND_ASK
        ).last()
    if draft.status == AssistantDraft.STATUS_PUBLISHED:
        published_turn = draft.turns.filter(
            role=AssistantTurn.ROLE_ASSISTANT, kind=AssistantTurn.KIND_PUBLISHED
        ).last()
    return render(
        request,
        "console/assistant_chat.html",
        {
            "draft": draft,
            "turns": list(draft.turns.order_by("id")),
            "templates": template_buttons(),
            "classes": classes,
            "classroom": draft.classroom,
            "editable": editable,
            "confirm_turn": confirm_turn,
            "asking_turn": asking_turn,
            "published_turn": published_turn,
            "request_id": uuid.uuid4(),
        },
    )
