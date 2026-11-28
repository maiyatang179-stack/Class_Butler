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
from apps.roster.permissions import is_admin, managed_class_ids, manages_any_class
from apps.workflows.assistant_flow import (
    FlowError,
    answer_choice,
    can_change_audience,
    can_change_on_behalf,
    can_change_team_setup,
    choice_target,
    choose_class,
    choose_template,
    confirm,
    discard,
    edit_field,
    ensure_card,
    handle_text,
    post_reply,
    prefetch_ai,
    start_or_resume,
)
from apps.workflows.assistant_prefs import (
    ai_available,
    deep_thinking_enabled,
    set_deep_thinking,
)
from apps.workflows.notice_templates import TEMPLATES, field_of, template_buttons

EDITABLE_FIELDS = ("title", "due_at", "location", "materials", "link", "submit_method", "remind_before", "on_behalf_of", "audience", "team_setup")
OPEN_STATUSES = (AssistantDraft.STATUS_COLLECTING, AssistantDraft.STATUS_CONFIRMING)


@login_required
def assistant_chat(request):
    """助手对话窗口：只有能管理班级的人能进，其他人 404。"""
    if not manages_any_class(request.user):
        raise Http404
    if request.method == "POST":
        return _post(request)
    return _page(request)


ACTIONS = ("template", "text", "choice", "confirm", "edit", "discard", "class", "thinking")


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
    if action == "thinking" and request.POST.get("value", "") not in ("on", "off"):
        return HttpResponseBadRequest("深度思考开关的值应为 on 或 off")
    return None


def _post(request):
    try:
        request_id = uuid.UUID(request.POST.get("request_id", ""))
    except ValueError:
        return HttpResponseBadRequest("请刷新助手页后再操作")
    invalid = _validate_params(request)
    if invalid is not None:
        return invalid
    # D-7：AI 预取在写事务之外执行，避免模型请求期间锁库
    action = request.POST.get("action", "")
    ai_items = None
    if action == "text":
        ai_items = prefetch_ai(request.user, request.POST.get("text", "").strip())
    with transaction.atomic():
        _entry, created = AssistantRequest.objects.get_or_create(
            user=request.user, request_id=request_id
        )
        if not created:
            return redirect("assistant-chat")
        result = None
        try:
            result = _dispatch(request, action, ai_items)
        except FlowError as exc:
            _reply_flow_error(request, exc)
        if isinstance(result, HttpResponseBadRequest):
            _entry.delete()
            return result
        if result is not None:
            return result
    return redirect("assistant-chat")


def _dispatch(request, action, ai_items=None):
    user = request.user
    if action == "template":
        choose_template(start_or_resume(user), request.POST.get("key", ""))
    elif action == "text":
        handle_text(start_or_resume(user), request.POST.get("text", "").strip(), ai_items=ai_items)
    elif action == "choice":
        answer_choice(choice_target(user), request.POST.get("value", ""))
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
    elif action == "thinking":
        # 第 10 批：只切换开关，不读草稿不插消息（绝不调 start_or_resume）
        set_deep_thinking(user, request.POST.get("value", "") == "on")
    return None


def _editable_field(draft, field: str) -> bool:
    """field 必须同时在可修改字段里、在当前模板的字段里。

    D-3：on_behalf_of 不走模板字段校验，只看 can_change_on_behalf。
    6A：audience 同样不走模板字段校验，只看 can_change_audience。
    6B：team_setup 各模板都有，只看 can_change_team_setup。
    """
    if draft.intent == "followup":
        return False
    if field not in EDITABLE_FIELDS:
        return False
    if draft.status != AssistantDraft.STATUS_CONFIRMING:
        return False
    if field == "on_behalf_of":
        return can_change_on_behalf(draft)
    if field == "audience":
        return can_change_audience(draft)
    if field == "team_setup":
        return can_change_team_setup(draft)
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
        post_reply(draft, exc.message)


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
        confirm_turn = ensure_card(draft)
        template_fields = {f.key for f in TEMPLATES[draft.template].fields} if draft.intent == "publish" else set()
        for key in EDITABLE_FIELDS:
            if key in template_fields:
                editable.append((key, field_of(draft.template, key).label))
        if draft.intent == "publish" and can_change_on_behalf(draft):
            editable.insert(0, ("on_behalf_of", "发布身份"))
        if draft.intent == "publish" and can_change_audience(draft):
            editable.insert(0, ("audience", "对象"))
        if draft.intent == "publish" and can_change_team_setup(draft):
            editable.append(("team_setup", "组队"))
    if draft.asking:
        asking_turn = draft.turns.filter(
            role=AssistantTurn.ROLE_ASSISTANT, kind=AssistantTurn.KIND_ASK
        ).last()
    if draft.status == AssistantDraft.STATUS_PUBLISHED:
        published_turn = draft.turns.filter(
            role=AssistantTurn.ROLE_ASSISTANT, kind=AssistantTurn.KIND_PUBLISHED
        ).last()
    thinking_on = deep_thinking_enabled(user)
    ai_ready = ai_available()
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
            "deep_thinking_on": thinking_on,
            "ai_ready": ai_ready,
            "thinking_hint": thinking_on and ai_ready and draft.classroom is not None and not draft.asking
            and (not draft.template
                 or (draft.status == AssistantDraft.STATUS_CONFIRMING and draft.intent == "publish")),
            "is_admin_user": is_admin(user),
        },
    )
