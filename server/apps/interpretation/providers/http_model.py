"""HTTP 模型适配器：调用供应商 HTTPS API，严格校验，故障统一降级草稿。

API Key 只在服务器环境变量；提供商支持结构化输出时传 JSON Schema，
否则解析 JSON 后同样严格校验。显式超时上限，超时即放弃不重试放大延迟。
"""

import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from django.conf import settings
from pydantic import ValidationError

from apps.interpretation.providers.base import ModelProvider
from apps.interpretation.schemas import (
    ChatRequest,
    ChatResult,
    ExtractRequest,
    ExtractResult,
    degraded_result,
    validate_result,
)

PROMPT_PATH = Path(__file__).resolve().parents[1] / "prompts" / "extract_zh_v2.txt"
CHAT_PROMPT_PATH = Path(__file__).resolve().parents[1] / "prompts" / "assistant_chat_zh_v1.txt"
WEEKDAYS = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")


def load_prompt() -> str:
    return PROMPT_PATH.read_text(encoding="utf-8")


def local_time(request: ExtractRequest | ChatRequest) -> datetime:
    """把发送时间换成班级所在时区的本地时间，再交给模型。

    sent_at 通常来自 timezone.now()（UTC）；直接发 UTC 时，北京时间 0～8 点
    模型会以为“今天”还是前一天，“明天/今天/后天”都会早一天。时区名无效时
    退回原值。
    """
    try:
        tz = ZoneInfo(request.timezone)
    except (ZoneInfoNotFoundError, ValueError, TypeError, OSError):
        return request.sent_at
    if request.sent_at.tzinfo is None:
        return request.sent_at.replace(tzinfo=tz)
    return request.sent_at.astimezone(tz)


class HttpModelProvider(ModelProvider):
    def __init__(self, base_url: str, model: str, api_key: str, timeout: float, prompt: str | None = None, structured=None):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.timeout = timeout
        self.structured = settings.MODEL_JSON_SCHEMA if structured is None else structured
        self.prompt = prompt or load_prompt()

    def extract(self, request: ExtractRequest) -> ExtractResult:
        local_sent = local_time(request)
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": self.prompt},
                {
                    "role": "user",
                    "content": json.dumps(
                        {
                            "text": request.text,
                            "sent_at": local_sent.isoformat(),
                            "weekday": WEEKDAYS[local_sent.weekday()],
                            "timezone": request.timezone,
                            "known_groups": request.known_groups,
                            "recent_notices": request.recent_notices,
                        },
                        ensure_ascii=False,
                    ),
                },
            ],
            "response_format": {"type": "json_object"},
        }
        if self.structured:
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "notice", "schema": ExtractResult.model_json_schema()},
            }
        try:
            response = httpx.post(
                f"{self.base_url}/chat/completions",
                json=payload,
                headers={"Authorization": f"Bearer {self.api_key}"},
                timeout=self.timeout,
            )
            response.raise_for_status()
            content = response.json()["choices"][0]["message"]["content"]
            data = json.loads(content)
            result = ExtractResult.model_validate(data)
            result = validate_result(request, result)
            result._verified_model = self.model
            return result
        except httpx.HTTPError:
            return degraded_result("模型服务不可用或超时")
        except (json.JSONDecodeError, KeyError, IndexError, TypeError) as e:
            return degraded_result(f"模型响应格式异常：{type(e).__name__}")
        except (ValidationError, ValueError) as e:
            return degraded_result(f"模型输出未通过校验：{e}")


    def chat(self, request: ChatRequest) -> ChatResult | None:
        """班务对话：回复老师并可给出草稿修改；任何故障返回 None，不抛异常。"""
        local_sent = local_time(request)
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": CHAT_PROMPT_PATH.read_text(encoding="utf-8")},
                {
                    "role": "user",
                    "content": json.dumps(
                        {
                            "text": request.text,
                            "sent_at": local_sent.isoformat(),
                            "weekday": WEEKDAYS[local_sent.weekday()],
                            "timezone": request.timezone,
                            "draft_card": request.draft_card,
                            "history": request.history,
                            "recent_notices": request.recent_notices,
                        },
                        ensure_ascii=False,
                    ),
                },
            ],
            "response_format": {"type": "json_object"},
        }
        if self.structured:
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "assistant_chat", "schema": ChatResult.model_json_schema()},
            }
        try:
            response = httpx.post(
                f"{self.base_url}/chat/completions",
                json=payload,
                headers={"Authorization": f"Bearer {self.api_key}"},
                timeout=self.timeout,
            )
            response.raise_for_status()
            content = response.json()["choices"][0]["message"]["content"]
            return ChatResult.model_validate(json.loads(content))
        except (httpx.HTTPError, json.JSONDecodeError, KeyError, IndexError, TypeError,
                ValidationError, ValueError):
            return None


def get_provider() -> ModelProvider:
    from apps.interpretation.configuration import active_configuration
    config = active_configuration()
    if config.ready:
        return HttpModelProvider(config.base_url, config.model, config.api_key,
                                 config.timeout, structured=config.structured)
    from apps.interpretation.providers.base import DeterministicFallbackProvider
    return DeterministicFallbackProvider()


# Compatibility with existing test fixtures, configuration is read for every request.
get_provider.cache_clear = lambda: None
