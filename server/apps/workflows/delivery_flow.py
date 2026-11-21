"""投递编排：网关领单与结果回报（gateway_api 只调本模块）。"""

from apps.delivery import services as delivery_services
from apps.delivery.models import GatewaySession
from apps.workflows.gateway_entry import GatewayApiError


def claim_commands(bot, lease_token: str, batch_size: int) -> dict:
    try:
        commands, skipped = delivery_services.claim_jobs(bot, lease_token, batch_size)
    except delivery_services.LeaseError as e:
        raise GatewayApiError(409, e.code, e.message) from e
    return {"commands": commands, "skipped": skipped}


def _verify_lease(bot, lease_token: str) -> None:
    valid = GatewaySession.objects.filter(bot=bot, lease_token=lease_token).exists()
    if not valid:
        raise GatewayApiError(409, "LEASE_INVALID", "租约不存在或已轮换")


def report_result(bot, command_id: str, lease_token: str, result: dict) -> dict:
    _verify_lease(bot, lease_token)
    try:
        return delivery_services.apply_result(bot, command_id, result)
    except delivery_services.OutboundJob.DoesNotExist as e:
        raise GatewayApiError(404, "COMMAND_NOT_FOUND", "命令不存在") from e
