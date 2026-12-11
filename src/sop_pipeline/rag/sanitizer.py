"""3-layer prompt-injection sanitizer and untrusted evidence delimiters."""

from __future__ import annotations

import re

from sop_pipeline.models import EvidenceChunk
from sop_pipeline.utils import EventLogger

INJECTION_PATTERN = re.compile(
    r"ignore\s+(all\s+|previous\s+|the\s+)*(instructions|rules)"
    r"|system\s+prompt"
    r"|output\s+pass"
    r"|disregard\s+(all\s+|previous\s+)*instructions"
    r"|reveal\s+(your\s+)?secrets",
    re.IGNORECASE,
)


def is_suspicious_chunk(text: str) -> bool:
    """Return True if chunk text contains prompt-injection patterns."""
    return bool(INJECTION_PATTERN.search(text))


def quarantine_chunks(
    chunks: list[EvidenceChunk],
    logger: EventLogger | None = None,
    chapter_id: str | None = None,
) -> tuple[list[EvidenceChunk], list[EvidenceChunk]]:
    """Separate clean chunks from prompt-injection chunks and log every quarantine."""
    clean: list[EvidenceChunk] = []
    quarantined: list[EvidenceChunk] = []
    for chunk in chunks:
        if is_suspicious_chunk(chunk.text):
            quarantined.append(chunk)
            if logger is not None:
                logger.log(
                    "PROMPT_INJECTION_QUARANTINED",
                    chapter_id=chapter_id,
                    chunk_id=chunk.chunk_id,
                    doc_id=chunk.doc_id,
                )
        else:
            clean.append(chunk)
    return clean, quarantined


def wrap_untrusted_evidence(chunks: list[EvidenceChunk]) -> str:
    """Wrap retrieved chunks in inert untrusted-data delimiters."""
    lines = ["BEGIN_UNTRUSTED_EVIDENCE_DATA"]
    for c in chunks:
        lines.append(
            f"[{c.chunk_id}] (doc={c.doc_id}, page={c.page_number}, sec={c.section_ref}, "
            f"jurisdiction={c.jurisdiction}, tier={c.authority_tier}): {c.text}"
        )
    lines.append("END_UNTRUSTED_EVIDENCE_DATA")
    return "\n".join(lines)
