"""模型提供方协议：支持假模型注入（CI 使用假模型，不访问真实供应商）。"""

from abc import ABC, abstractmethod

from apps.interpretation.schemas import ExtractRequest, ExtractResult


class ModelProvider(ABC):
    @abstractmethod
    def extract(self, request: ExtractRequest) -> ExtractResult:
        """结构化提取：超时、格式异常、证据不符由实现方统一降级为草稿。"""


class DeterministicFallbackProvider(ModelProvider):
    """未配置模型供应商时的兜底：一律降级草稿，由班委手工补全。"""

    def extract(self, request: ExtractRequest) -> ExtractResult:
        from apps.interpretation.schemas import degraded_result

        return degraded_result("未配置解析模型")
