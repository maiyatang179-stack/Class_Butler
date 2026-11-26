"""拉取 OpenAI 兼容服务的模型列表（GET {base_url}/models）。

只读：不保存任何东西。出错时抛 ModelListError，说明文字可以直接展示给
管理员，绝不包含 API Key 或响应正文。
"""

import json

import httpx

MAX_MODELS = 500
MAX_TIMEOUT_SECONDS = 15.0
MAX_BODY_BYTES = 2 * 1024 * 1024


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


def _fetch(url: str, api_key: str, timeout: float) -> tuple[int, bytes]:
    """发请求并读取响应体（最多 MAX_BODY_BYTES）；返回 (状态码, 响应体)。"""
    with httpx.stream("GET", url, headers={"Authorization": f"Bearer {api_key}"},
                      timeout=timeout, follow_redirects=False) as response:
        body = bytearray()
        for chunk in response.iter_bytes():
            body.extend(chunk)
            if len(body) > MAX_BODY_BYTES:
                raise ModelListError("返回内容过大，请手动填写模型名")
        return response.status_code, bytes(body)


def list_models(base_url: str, api_key: str, timeout: float) -> list[str]:
    """返回去重并按字母排序的模型名，最多 MAX_MODELS 个。"""
    try:
        status, body = _fetch(f"{base_url.rstrip('/')}/models", api_key,
                              min(float(timeout), MAX_TIMEOUT_SECONDS))
    except ModelListError:
        raise
    except httpx.TimeoutException:
        raise ModelListError("连接模型服务超时，请检查地址或稍后再试") from None
    except httpx.HTTPError:
        raise ModelListError("连不上模型服务，请检查地址") from None
    except Exception:  # InvalidURL、IDNA 编码错误等不属于 HTTPError 的地址问题
        raise ModelListError("API 基础地址格式不正确，请检查后再试") from None
    if status in (401, 403):
        raise ModelListError("API Key 不对，或者没有权限")
    if status == 404:
        raise ModelListError("这个地址不支持列出模型，请手动填写模型名")
    if not 200 <= status < 300:
        raise ModelListError(f"模型服务返回错误（{status}），请手动填写模型名")
    try:
        payload = json.loads(body)
    except ValueError:
        raise ModelListError("返回内容无法识别，请手动填写模型名") from None
    models = sorted(set(_model_ids(payload)), key=lambda name: (name.lower(), name))
    if not models:
        raise ModelListError("没有找到可用模型，请手动填写模型名")
    return models[:MAX_MODELS]
