"""拉取 OpenAI 兼容服务的模型列表（GET {base_url}/models）。

只读：不保存任何东西。出错时抛 ModelListError，说明文字可以直接展示给
管理员，绝不包含 API Key 或响应正文。
"""

import httpx

MAX_MODELS = 500
MAX_TIMEOUT_SECONDS = 15.0


class ModelListError(Exception):
    """拉取模型列表失败，消息为面向管理员的中文说明。"""


def _model_ids(payload) -> list[str]:
    items = payload
    if isinstance(payload, dict):
        items = payload.get("data", payload.get("models"))
    if not isinstance(items, list):
        raise ModelListError("返回内容无法识别，请手动填写模型名")
    ids = []
    for item in items:
        value = item.get("id") or item.get("name") if isinstance(item, dict) else item
        if isinstance(value, str) and value.strip():
            ids.append(value.strip())
    return ids


def list_models(base_url: str, api_key: str, timeout: float) -> list[str]:
    """返回去重并按字母排序的模型名，最多 MAX_MODELS 个。"""
    try:
        response = httpx.get(
            f"{base_url.rstrip('/')}/models",
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=min(float(timeout), MAX_TIMEOUT_SECONDS),
            follow_redirects=False,
        )
    except httpx.TimeoutException:
        raise ModelListError("连接模型服务超时，请检查地址或稍后再试") from None
    except httpx.HTTPError:
        raise ModelListError("连不上模型服务，请检查地址") from None
    if response.status_code in (401, 403):
        raise ModelListError("API Key 不对，或者没有权限")
    if response.status_code == 404:
        raise ModelListError("这个地址不支持列出模型，请手动填写模型名")
    if not response.is_success:
        raise ModelListError(f"模型服务返回错误（{response.status_code}），请手动填写模型名")
    try:
        payload = response.json()
    except ValueError:
        raise ModelListError("返回内容无法识别，请手动填写模型名") from None
    models = sorted(set(_model_ids(payload)), key=lambda name: (name.lower(), name))
    if not models:
        raise ModelListError("没有找到可用模型，请手动填写模型名")
    return models[:MAX_MODELS]
