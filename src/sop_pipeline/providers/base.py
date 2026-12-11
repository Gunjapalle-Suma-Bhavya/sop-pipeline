"""Base provider protocol and typed fault exceptions."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from sop_pipeline.models import EvidenceChunk


class ProviderError(RuntimeError):
    """Base error raised by an LLM provider."""


class ProviderTimeoutError(ProviderError):
    """Raised when an LLM provider request times out."""


class ProviderTruncationError(ProviderError):
    """Raised when an LLM response is cut off at token limit (finish_reason='length')."""

    def __init__(self, partial_text: str, finish_reason: str = "length") -> None:
        super().__init__(f"Truncated response (finish_reason={finish_reason})")
        self.partial_text = partial_text
        self.finish_reason = finish_reason


class BaseLLMProvider(ABC):
    """Interface implemented by both FaultInjectingMockProvider and live API adapters."""

    model: str = "base"

    @abstractmethod
    def complete(
        self,
        chapter_id: str,
        title: str,
        evidence: list[EvidenceChunk],
        static_payload: dict[str, Any] | None = None,
        upstream_context: dict[str, Any] | None = None,
        attempt: int = 1,
    ) -> str:
        """Generate ChapterDraft JSON for a chapter."""

    @abstractmethod
    def repair_fields(
        self,
        chapter_id: str,
        current_draft: dict[str, Any],
        failing_fields: list[str],
        errors: list[str],
        evidence: list[EvidenceChunk],
        attempt: int = 1,
    ) -> str:
        """Targeted repair of only failing fields in ChapterDraft JSON."""

    def audit_chapter(
        self,
        chapter_id: str,
        draft: dict[str, Any],
        evidence: list[EvidenceChunk],
    ) -> dict[str, Any] | None:
        """Optional LLM-as-a-Judge rubric anchor output (None falls back to deterministic rules)."""
        return None

    def check_consistency(self, drafts: dict[str, dict[str, Any]]) -> dict[str, list[str]]:
        """Optional secondary LLM semantic consistency check across chapters."""
        return {}
