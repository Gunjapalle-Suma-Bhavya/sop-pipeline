"""Pre-flight context-window budgeting (output_cap + 10% safety cushion; 15/10/15/60 split)."""

from __future__ import annotations

from sop_pipeline.models import EvidenceChunk


def count_tokens(text: str) -> int:
    """Estimate token count via tiktoken with deterministic char/4 fallback."""
    if not text:
        return 0
    try:
        import tiktoken

        enc = tiktoken.get_encoding("cl100k_base")
        return len(enc.encode(text))
    except Exception:
        return max(1, len(text) // 4)


def select_evidence_within_budget(
    evidence: list[EvidenceChunk],
    *,
    context_limit: int = 8192,
    output_cap: int = 1500,
) -> list[EvidenceChunk]:
    """
    Reserve output_cap + 10% safety cushion and truncate retrieved evidence on chunk boundaries
    to fit within the 60% evidence budget.
    """
    reserved = int(output_cap * 1.10)
    remaining_input = max(512, context_limit - reserved)
    evidence_budget = int(remaining_input * 0.60)

    kept: list[EvidenceChunk] = []
    used = 0
    for chunk in evidence:
        toks = count_tokens(chunk.text)
        if kept and used + toks > evidence_budget:
            break
        kept.append(chunk)
        used += toks
    return kept
