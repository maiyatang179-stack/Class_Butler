"""向服务器上报事件、领取命令、回报结果。主动发起 HTTPS，不监听入站端口。"""

import httpx


class TransportError(Exception):
    pass


class ApiStatusError(Exception):
    def __init__(self, status_code: int, code: str, message: str):
        self.status_code = status_code
        self.code = code
        self.message = message
        super().__init__(message)


class Transport:
    def __init__(self, base_url: str, token: str, timeout: float = 10.0):
        self.client = httpx.Client(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {token}"},
            timeout=timeout,
        )

    def close(self) -> None:
        self.client.close()

    def _post(self, path: str, payload: dict) -> tuple[int, dict]:
        try:
            resp = self.client.post(path, json=payload)
        except httpx.HTTPError as e:
            raise TransportError(str(e)) from e
        try:
            body = resp.json()
        except ValueError as exc:
            if resp.is_success:
                raise TransportError("invalid JSON from the gateway") from exc
            body = {}
        if 300 <= resp.status_code < 400 or not isinstance(body, dict):
            raise TransportError("unexpected gateway response")
        if resp.is_success and not resp.headers.get("content-type", "").startswith("application/json"):
            raise TransportError("expected a JSON response from the gateway")
        if resp.status_code >= 500:
            raise TransportError(f"server error {resp.status_code}")
        if resp.status_code >= 400:
            raise ApiStatusError(resp.status_code, body.get("code", "UNKNOWN"), body.get("message", ""))
        return resp.status_code, body

    def heartbeat(self, bot_key: str, fingerprint: str, instance_id: str, epoch: int, version: str = "", adapter_mode: str = "") -> dict:
        _, body = self._post(
            "/api/gateway/v1/heartbeat",
            {
                "bot_key": bot_key,
                "account_fingerprint": fingerprint,
                "instance_id": instance_id,
                "epoch": epoch,
                "logged_in": True,
                "version": version,
                "adapter_mode": adapter_mode,
            },
        )
        if not body.get("lease_token"):
            raise TransportError("gateway heartbeat missing lease token")
        return body

    def report_event(self, payload: dict) -> tuple[int, dict]:
        return self._post("/api/gateway/v1/events", payload)

    def report_roster_snapshot(self, bot_key: str, room_key: str, members: list[dict]) -> dict:
        _, body = self._post(
            "/api/gateway/v1/roster-snapshots",
            {"bot_key": bot_key, "room_key": room_key, "snapshot_at": "", "members": members},
        )
        return body

    def claim_commands(self, bot_key: str, lease_token: str, batch_size: int) -> list[dict]:
        _, body = self._post(
            "/api/gateway/v1/commands/claim",
            {"bot_key": bot_key, "lease_token": lease_token, "batch_size": batch_size},
        )
        return body.get("commands", [])

    def report_result(self, command_id: str, lease_token: str, result: dict) -> tuple[int, dict]:
        payload = {
            "command_id": command_id,
            "lease_token": lease_token,
            "status": result["status"],
            "executed_at": result.get("executed_at") or "",
            "provider_message_id": result.get("provider_message_id"),
            "error_code": result.get("error_code"),
        }
        return self._post(f"/api/gateway/v1/commands/{command_id}/result", payload)
