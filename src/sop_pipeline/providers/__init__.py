"""LLM provider layer."""

from .base import (
    BaseLLMProvider,
    ProviderAuditError,
    ProviderError,
    ProviderTimeoutError,
    ProviderTruncationError,
)
from .live import OpenAICompatibleProvider
from .mock import FaultInjectingMockProvider, parse_fault_scenario

__all__ = [
    "BaseLLMProvider",
    "FaultInjectingMockProvider",
    "OpenAICompatibleProvider",
    "ProviderAuditError",
    "ProviderError",
    "ProviderTimeoutError",
    "ProviderTruncationError",
    "parse_fault_scenario",
]
