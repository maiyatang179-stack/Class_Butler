import json

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from pydantic import ValidationError

from apps.gateway_api.auth import ApiError, authenticate, ensure_bot_matches
from apps.gateway_api.dto import (
    ClaimModel,
    CommandResultModel,
    HeartbeatModel,
    InboundEventModel,
    RosterSnapshotModel,
)
from apps.workflows import gateway_entry


def _error(request, status: int, code: str, message: str) -> JsonResponse:
    return JsonResponse(
        {"code": code, "message": message, "trace_id": getattr(request, "trace_id", "")},
        status=status,
    )


def _json_body(request) -> dict:
    try:
        return json.loads(request.body.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        raise ApiError(422, "SCHEMA_INVALID", "请求体不是合法 JSON") from e


@csrf_exempt
@require_POST
def heartbeat(request):
    try:
        bot = authenticate(request)
        data = HeartbeatModel.model_validate(_json_body(request))
        ensure_bot_matches(bot, data.bot_key)
        result = gateway_entry.handle_heartbeat(
            bot, data.account_fingerprint, data.instance_id, data.epoch, data.adapter_mode
        )
        return JsonResponse(result)
    except gateway_entry.GatewayApiError as e:
        return _error(request, e.status, e.code, e.message)
    except ApiError as e:
        return _error(request, e.status, e.code, e.message)
    except ValidationError:
        return _error(request, 422, "SCHEMA_INVALID", "载荷字段校验失败")


@csrf_exempt
@require_POST
def events(request):
    try:
        bot = authenticate(request)
        data = InboundEventModel.model_validate(_json_body(request))
        ensure_bot_matches(bot, data.bot_key)
        status_code, result = gateway_entry.accept_event(bot, data.model_dump())
        return JsonResponse(result, status=status_code)
    except ApiError as e:
        return _error(request, e.status, e.code, e.message)
    except ValidationError:
        return _error(request, 422, "SCHEMA_INVALID", "载荷字段校验失败")


@csrf_exempt
@require_POST
def roster_snapshots(request):
    try:
        bot = authenticate(request)
        data = RosterSnapshotModel.model_validate(_json_body(request))
        ensure_bot_matches(bot, data.bot_key)
        result = gateway_entry.accept_roster_snapshot(
            bot, data.room_key, [m.model_dump() for m in data.members]
        )
        return JsonResponse(result)
    except ApiError as e:
        return _error(request, e.status, e.code, e.message)
    except gateway_entry.GatewayApiError as e:
        return _error(request, e.status, e.code, e.message)
    except ValidationError:
        return _error(request, 422, "SCHEMA_INVALID", "载荷字段校验失败")


@csrf_exempt
@require_POST
def commands_claim(request):
    try:
        bot = authenticate(request)
        data = ClaimModel.model_validate(_json_body(request))
        ensure_bot_matches(bot, data.bot_key)
        from apps.workflows import delivery_flow

        result = delivery_flow.claim_commands(bot, data.lease_token, data.batch_size)
        return JsonResponse(result)
    except ApiError as e:
        return _error(request, e.status, e.code, e.message)
    except gateway_entry.GatewayApiError as e:
        return _error(request, e.status, e.code, e.message)
    except ValidationError:
        return _error(request, 422, "SCHEMA_INVALID", "载荷字段校验失败")


@csrf_exempt
@require_POST
def command_result(request, command_id: str):
    try:
        bot = authenticate(request)
        data = CommandResultModel.model_validate(_json_body(request))
        if data.command_id != command_id:
            raise ApiError(422, "COMMAND_MISMATCH", "路径与载荷 command_id 不一致")
        from apps.workflows import delivery_flow

        result = delivery_flow.report_result(bot, data.command_id, data.lease_token, data.model_dump())
        return JsonResponse(result)
    except ApiError as e:
        return _error(request, e.status, e.code, e.message)
    except gateway_entry.GatewayApiError as e:
        return _error(request, e.status, e.code, e.message)
    except ValidationError:
        return _error(request, 422, "SCHEMA_INVALID", "载荷字段校验失败")
