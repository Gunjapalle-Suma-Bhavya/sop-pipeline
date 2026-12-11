"""Deterministic schema, placeholder, and citation resolution utilities."""

from __future__ import annotations

import re

from sop_pipeline.models import PLACEHOLDER_PATTERN, ChapterDraft, EvidenceChunk

INLINE_CIT_PATTERN = re.compile(r"\[CIT:[A-Za-z0-9_:-]+\]")


def find_placeholders(text: str) -> list[str]:
    """Return any unresolved placeholder tokens matched in text."""
    return [m.group(0) for m in PLACEHOLDER_PATTERN.finditer(text)]


def validate_draft_deterministic(
    raw_json: str,
    expected_chapter_id: str,
    evidence: list[EvidenceChunk],
    static_hashes: dict[str, str] | None = None,
) -> tuple[ChapterDraft | None, list[str], list[str]]:
    """
    Validate raw JSON against ChapterDraft, placeholders, and known evidence IDs.

    Returns (parsed_draft_or_none, error_codes, failing_field_paths).
    """
    errors: list[str] = []
    failing_fields: list[str] = []

    try:
        draft = ChapterDraft.model_validate_json(raw_json)
    except Exception as exc:
        msg = str(exc)
        if "placeholder" in msg.lower():
            try:
                import json

                raw_obj = json.loads(raw_json)
                bad_fields: list[str] = []
                for idx, step in enumerate(raw_obj.get("steps", [])):
                    for fname in ("owner", "action", "contact"):
                        val = step.get(fname)
                        if isinstance(val, str) and find_placeholders(val):
                            bad_fields.append(f"steps[{idx}].{fname}")
                return None, ["PLACEHOLDER"], bad_fields or ["steps"]
            except Exception:
                return None, ["PLACEHOLDER"], ["steps"]
        return None, ["SCHEMA"], ["$"]

    if draft.id != expected_chapter_id:
        errors.append("WRONG_CHAPTER")
        failing_fields.append("id")

    known_ids = {c.chunk_id for c in evidence}
    if static_hashes:
        known_ids.update(static_hashes.keys())

    for idx, step in enumerate(draft.steps):
        for field_name, val in (("owner", step.owner), ("action", step.action), ("contact", step.contact)):
            if val and find_placeholders(val):
                errors.append("PLACEHOLDER")
                failing_fields.append(f"steps[{idx}].{field_name}")

        if not set(step.evidence_ids).issubset(known_ids):
            errors.append("UNSUPPORTED_CLAIM")
            failing_fields.append(f"steps[{idx}].evidence_ids")

        # Also check any inline [CIT:...] tags inside action text
        for match in INLINE_CIT_PATTERN.finditer(step.action):
            tag = match.group(0)[1:-1]  # strip [ and ]
            if tag not in known_ids:
                errors.append("UNSUPPORTED_CLAIM")
                failing_fields.append(f"steps[{idx}].action")

    # Deduplicate preserving order
    errors = list(dict.fromkeys(errors))
    failing_fields = list(dict.fromkeys(failing_fields))
    return draft, errors, failing_fields
