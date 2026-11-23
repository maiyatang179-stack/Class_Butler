"""HTTP 模型适配器：调用供应商 HTTPS API，严格校验，故障统一降级草稿。

API Key 只在服务器环境变量；提供商支持结构化输出时传 JSON Schema，
否则解析 JSON 后同样严格校验。显式超时上限，超时即放弃不重试放大延迟。
"""

import json
from pathlib import Path

import httpx
from django.conf import settings
from pydantic import ValidationError

from apps.interpretation.providers.base import ModelProvider
from apps.interpretation.schemas import (
    ExtractRequest,
    ExtractResult,
    degraded_result,
    validate_result,
)

PROMPT_PATH = Path(__file__).resolve().parents[1] / "prompts" / "extract_zh_v1.txt"


def load_prompt() -> str:
    return PROMPT_PATH.read_text(encoding="utf-8")


class HttpModelProvider(ModelProvider):
    def __init__(self, base_url: str, model: str, api_key: str, timeout: float, prompt: str | None = None, structured=None):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.timeout = timeout
        self.structured = settings.MODEL_JSON_SCHEMA if structured is None else structured
        self.prompt = prompt or load_prompt()

    def extract(self, request: ExtractRequest) -> ExtractResult:
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": self.prompt},
                {
                    "role": "user",
                    "content": json.dumps(
                        {
                            "text": request.text,
                            "sent_at": request.sent_at.isoformat(),
                            "timezone": request.timezone,
                            "known_groups": request.known_groups,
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


def get_provider() -> ModelProvider:
    from apps.interpretation.configuration import active_configuration
    config = active_configuration()
    if config.base_url and config.model and config.api_key:
        return HttpModelProvider(config.base_url, config.model, config.api_key,
                                 config.timeout, structured=config.structured)
    from apps.interpretation.providers.base import DeterministicFallbackProvider
    return DeterministicFallbackProvider()


# Compatibility with existing test fixtures, configuration is read for every request.
get_provider.cache_clear = lambda: None
