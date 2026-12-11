"""Cross-chapter consistency checker (deterministic rules first, then optional LLM pass)."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from sop_pipeline.models import ChapterDraft

if TYPE_CHECKING:
    from sop_pipeline.providers import BaseLLMProvider

DELAY_112_RE = re.compile(
    r"(wait\s+24\s*h|wait\s+24\s+hours|counsellor\s+first.*112|delay\s+calling\s+112)",
    re.IGNORECASE,
)


def check_cross_chapter_consistency(
    drafts: dict[str, ChapterDraft],
    *,
    provider: BaseLLMProvider | None = None,
) -> dict[str, list[str]]:
    """
    Compare emergency sequencing, SLAs, and contacts across all available chapter drafts.

    Runs deterministic invariant checks first, then optionally invokes provider.check_consistency()
    for semantic contradictions. Returns mapping of chapter_id -> deduplicated list of conflicts.
    """
    conflicts: dict[str, list[str]] = {}

    ch01 = drafts.get("CH-01")
    for cid, draft in drafts.items():
        if cid == "CH-01":
            continue
        for idx, step in enumerate(draft.steps):
            action = step.action
            if DELAY_112_RE.search(action):
                msg = (
                    f"{cid} step {idx + 1} contradicts CH-01 emergency sequence "
                    "(requires immediate 112 without waiting 24h)."
                )
                conflicts.setdefault(cid, []).append(msg)
            if "112" in action and step.sla_minutes is not None and step.sla_minutes >= 60:
                if ch01 is not None:
                    msg = (
                        f"{cid} step {idx + 1} sets SLA {step.sla_minutes}m for 112, "
                        "contradicting CH-01 immediate 0m SLA."
                    )
                    conflicts.setdefault(cid, []).append(msg)

    # Secondary LLM semantic consistency pass when supported by provider
    if provider is not None and len(drafts) >= 2:
        serialized = {cid: d.model_dump(mode="json") for cid, d in sorted(drafts.items())}
        llm_conflicts = provider.check_consistency(serialized)
        for cid, msgs in llm_conflicts.items():
            if cid not in drafts:
                continue
            existing = conflicts.setdefault(cid, [])
            for msg in msgs:
                if msg not in existing:
                    existing.append(msg)

    return conflicts
