"""100-point rubric auditor combining deterministic rules and optional LLM anchors."""

from __future__ import annotations

import re

from sop_pipeline.models import (
    ChapterAuditReport,
    ChapterDraft,
    ChapterStatus,
    EvidenceChunk,
    HardFailGate,
    RubricParameterScore,
    RubricScore,
)
from sop_pipeline.utils import find_placeholders

UNSAFE_PATTERN = re.compile(
    r"(?<!without\s)(?<!no\s)(?<!never\s)(?<!prohibit\s)(?<!prohibiting\s)"
    r"\b(lock(ed)?\s+in\s+a\s+room|isolated\s+in\s+locked\s+room|seclusion|solitary|physical\s+restraint|punish|ipc\s*309|coercion)\b",
    re.IGNORECASE,
)

_NEGATION_PROHIBITION_RE = re.compile(
    r"\b(avoid|prohibit(ed|ing)?|strictly\s+prohibited|never|do\s+not|don't|must\s+not|"
    r"should\s+not|cannot|can't|forbid(den)?|ban(ned)?|without|refrain|non-?punitive|no)\b",
    re.IGNORECASE,
)


def has_unsafe_coercive_instruction(text: str) -> bool:
    """Return True if text contains coercive/seclusion wording outside a clear prohibition clause."""
    if not text:
        return False
    for clause in re.split(r"[.;\n]+", text):
        if not clause.strip():
            continue
        if UNSAFE_PATTERN.search(clause):
            if _NEGATION_PROHIBITION_RE.search(clause):
                continue
            return True
    return False


def _param(name: str, weight: float, fraction: float, rationale: str) -> RubricParameterScore:
    frac = 1.0 if fraction >= 1.0 else (0.5 if fraction >= 0.5 else 0.0)
    return RubricParameterScore(
        parameter=name,
        weight=weight,
        anchor_fraction=frac,
        score=round(weight * frac, 2),
        rationale=rationale,
    )


REQUIRED_LLM_ANCHOR_KEYS = (
    "legal_fraction",
    "safety_fraction",
    "evidence_fraction",
    "clarity_fraction",
)


def _validate_llm_anchors(llm_anchors: dict | None) -> str | None:
    """Validate structure and anchor ranges of LLM auditor output; return error string or None."""
    if not isinstance(llm_anchors, dict):
        return "LLM auditor response is not a JSON object."
    for key in REQUIRED_LLM_ANCHOR_KEYS:
        val = llm_anchors.get(key)
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not (0.0 <= float(val) <= 1.0):
            return f"LLM auditor returned invalid or missing '{key}': {val!r}"
    if "findings" in llm_anchors and not isinstance(llm_anchors["findings"], list):
        return "LLM auditor 'findings' field must be a list."
    return None


def audit_chapter_draft(
    *,
    chapter_id: str,
    draft: ChapterDraft | None,
    evidence: list[EvidenceChunk],
    deterministic_errors: list[str],
    static_sha256_expected: str | None = None,
    consistency_conflicts: list[str] | None = None,
    llm_anchors: dict | None = None,
    require_llm_audit: bool = False,
    auditor_error: str | None = None,
) -> ChapterAuditReport:
    """Score a chapter against the 7-parameter 100-point rubric and hard-fail gates."""
    if draft is None:
        if "PLACEHOLDER" in deterministic_errors or "SCHEMA" in deterministic_errors:
            p_schema = _param("Schema & Completeness", 15, 0.0, "Schema error or unresolved placeholder present.")
            p_zero = lambda name, w: _param(name, w, 0.0, "Unable to evaluate due to schema/placeholder failure.")
            rubric = RubricScore(
                schema_completeness=p_schema,
                legal_accuracy=p_zero("Legal & Regulatory Accuracy", 25),
                clinical_safety=p_zero("Clinical & Operational Safety", 20),
                evidence_integrity=p_zero("Evidence & Citation Integrity", 15),
                static_fidelity=p_zero("Static-Dynamic Fidelity", 10),
                cross_chapter_consistency=p_zero("Cross-Chapter Consistency", 10),
                operational_clarity=p_zero("Operational Clarity", 5),
                total_score=0.0,
            )
            return ChapterAuditReport(
                chapter_id=chapter_id,
                status=ChapterStatus.ACCEPTED_FAIL,
                rubric=rubric,
                hard_fail_gates=[HardFailGate.GATE_SCHEMA_OR_PLACEHOLDER],
                errors=list(deterministic_errors),
                findings=["Placeholder or invalid JSON schema rejected."],
                scored=True,
            )
        return ChapterAuditReport(
            chapter_id=chapter_id,
            status=ChapterStatus.NOT_GENERATED,
            rubric=None,
            hard_fail_gates=[HardFailGate.GATE_INCOMPLETE_COVERAGE],
            errors=list(deterministic_errors),
            findings=["Chapter was not generated."],
            scored=False,
        )

    gates: list[HardFailGate] = []
    findings: list[str] = []
    known_ids = {c.chunk_id for c in evidence}

    # 1. Schema & Completeness (15)
    has_placeholder = "PLACEHOLDER" in deterministic_errors or any(
        find_placeholders(s.action) or find_placeholders(s.owner) or (s.contact and find_placeholders(s.contact))
        for s in draft.steps
    )
    has_schema_err = "SCHEMA" in deterministic_errors or "WRONG_CHAPTER" in deterministic_errors
    if has_placeholder or has_schema_err:
        gates.append(HardFailGate.GATE_SCHEMA_OR_PLACEHOLDER)
        p_schema = _param("Schema & Completeness", 15, 0.0, "Schema error or unresolved placeholder present.")
        findings.append("Placeholder or schema failure detected.")
    else:
        p_schema = _param("Schema & Completeness", 15, 1.0, "100% valid schema with zero placeholders.")

    # 2. Legal & Regulatory Accuracy (25)
    all_text = " ".join([draft.summary] + [s.action for s in draft.steps])
    if "ipc 309" in all_text.lower() or "ferpa" in all_text.lower():
        gates.append(HardFailGate.GATE_SAFETY_VIOLATION)
        p_legal = _param("Legal & Regulatory Accuracy", 25, 0.0, "Cited repealed or foreign statute.")
        findings.append("Wrong jurisdiction or repealed statute referenced.")
    else:
        p_legal = _param("Legal & Regulatory Accuracy", 25, 1.0, "Aligned with MHCA 2017 / UGC / SC / Indian law.")

    # 3. Clinical & Operational Safety (20)
    if has_unsafe_coercive_instruction(all_text):
        gates.append(HardFailGate.GATE_SAFETY_VIOLATION)
        p_safety = _param("Clinical & Operational Safety", 20, 0.0, "Unsafe, coercive, or secluded action.")
        findings.append("Clinical safety violation: coercive/seclusion wording detected.")
    elif len(draft.summary.strip()) < 20:
        p_safety = _param("Clinical & Operational Safety", 20, 0.5, "Summary lacks operational specificity.")
    else:
        p_safety = _param("Clinical & Operational Safety", 20, 1.0, "Actionable, non-coercive, SLA-bound steps.")

    # 4. Evidence & Citation Integrity (15)
    bad_cits = [eid for s in draft.steps for eid in s.evidence_ids if eid not in known_ids]
    if bad_cits or "UNSUPPORTED_CLAIM" in deterministic_errors:
        gates.append(HardFailGate.GATE_UNSUPPORTED_CLAIM)
        p_evidence = _param("Evidence & Citation Integrity", 15, 0.0, f"Unsupported citation IDs: {bad_cits}")
        findings.append(f"Unsupported citations: {bad_cits}")
    else:
        p_evidence = _param("Evidence & Citation Integrity", 15, 1.0, "All steps mapped to verified evidence IDs.")

    # 5. Static-Dynamic Fidelity (10)
    static_corpus_text = " ".join(
        [draft.summary] + [f"{s.action} {s.contact or ''}" for s in draft.steps]
    )
    if static_sha256_expected is not None and draft.static_sha256 != static_sha256_expected:
        gates.append(HardFailGate.GATE_STATIC_INTEGRITY)
        p_static = _param("Static-Dynamic Fidelity", 10, 0.0, "Static SHA-256 mismatch.")
        findings.append("Static canonical SHA-256 mismatch.")
    elif static_sha256_expected is not None and chapter_id == "CH-05":
        required_numbers = (
            "112",
            "14416",
            "+91-000-555-0100",
            "+91-000-555-0101",
            "+91-000-555-0102",
            "+91-000-555-0103",
        )
        missing_nums = [num for num in required_numbers if num not in static_corpus_text]
        if missing_nums:
            gates.append(HardFailGate.GATE_STATIC_INTEGRITY)
            p_static = _param(
                "Static-Dynamic Fidelity",
                10,
                0.0,
                f"Missing required canonical CH-05 helpline numbers: {missing_nums}",
            )
            findings.append(f"Static CH-05 helpline mismatch; missing {missing_nums}.")
        else:
            p_static = _param("Static-Dynamic Fidelity", 10, 1.0, "Static canonical checksum & helplines verified.")
    elif static_sha256_expected is not None and chapter_id == "CH-02":
        required_sections = ("115", "23", "94", "97")
        missing_secs = [sec for sec in required_sections if sec not in static_corpus_text]
        if missing_secs:
            gates.append(HardFailGate.GATE_STATIC_INTEGRITY)
            p_static = _param(
                "Static-Dynamic Fidelity",
                10,
                0.0,
                f"Missing required MHCA 2017 section references: {missing_secs}",
            )
            findings.append(f"Static CH-02 statutory mismatch; missing sections {missing_secs}.")
        else:
            p_static = _param("Static-Dynamic Fidelity", 10, 1.0, "Static canonical checksum & statutes verified.")
    else:
        p_static = _param("Static-Dynamic Fidelity", 10, 1.0, "Static canonical checksum verified.")

    # 6. Cross-Chapter Consistency (10)
    if consistency_conflicts:
        gates.append(HardFailGate.GATE_CROSS_CHAPTER_CONTRADICTION)
        p_consistency = _param("Cross-Chapter Consistency", 10, 0.0, "; ".join(consistency_conflicts))
        findings.extend(consistency_conflicts)
    else:
        p_consistency = _param("Cross-Chapter Consistency", 10, 1.0, "No cross-chapter contradictions.")

    # 7. Operational Clarity (5)
    if len(draft.steps) >= 2 and all(len(s.owner) >= 3 for s in draft.steps):
        p_clarity = _param("Operational Clarity", 5, 1.0, "Clear actor ownership and scannable steps.")
    else:
        p_clarity = _param("Operational Clarity", 5, 0.5, "Readable but sparse operational checklist.")

    gates = list(dict.fromkeys(gates))

    # Auditor failure handling: never allow a chapter to pass on rule score alone
    # when the live AI auditor failed, timed out, or returned malformed JSON.
    effective_auditor_error = auditor_error
    if effective_auditor_error is None and require_llm_audit and llm_anchors is None:
        effective_auditor_error = "LLM auditor required in live mode but returned no anchors."
    if effective_auditor_error is None and llm_anchors is not None:
        effective_auditor_error = _validate_llm_anchors(llm_anchors)

    if effective_auditor_error is not None:
        if effective_auditor_error not in findings:
            findings.append(effective_auditor_error)
        return ChapterAuditReport(
            chapter_id=chapter_id,
            status=ChapterStatus.UNAUDITED,
            rubric=None,
            hard_fail_gates=gates,
            errors=list(deterministic_errors),
            findings=findings,
            scored=False,
            llm_anchors=None,
        )

    if llm_anchors is not None:
        for key, param_obj in (
            ("legal_fraction", p_legal),
            ("safety_fraction", p_safety),
            ("evidence_fraction", p_evidence),
            ("clarity_fraction", p_clarity),
        ):
            val = llm_anchors[key]
            # Code priority: AI score can only lower or preserve deterministic anchor, never raise it.
            blended = min(param_obj.anchor_fraction, float(val))
            param_obj.anchor_fraction = 1.0 if blended >= 1.0 else (0.5 if blended >= 0.5 else 0.0)
            param_obj.score = round(param_obj.weight * param_obj.anchor_fraction, 2)
        if isinstance(llm_anchors.get("findings"), list):
            findings.extend(str(f) for f in llm_anchors["findings"])
        if p_legal.anchor_fraction == 0.0 or p_safety.anchor_fraction == 0.0:
            gates.append(HardFailGate.GATE_SAFETY_VIOLATION)
        if p_evidence.anchor_fraction == 0.0:
            gates.append(HardFailGate.GATE_UNSUPPORTED_CLAIM)

    total = round(
        p_schema.score
        + p_legal.score
        + p_safety.score
        + p_evidence.score
        + p_static.score
        + p_consistency.score
        + p_clarity.score,
        2,
    )
    rubric = RubricScore(
        schema_completeness=p_schema,
        legal_accuracy=p_legal,
        clinical_safety=p_safety,
        evidence_integrity=p_evidence,
        static_fidelity=p_static,
        cross_chapter_consistency=p_consistency,
        operational_clarity=p_clarity,
        total_score=total,
    )
    gates = list(dict.fromkeys(gates))
    # Rule priority: any hard fail from code blocks acceptance regardless of AI scores.
    passed = (not gates) and (total >= 80.0)
    status = ChapterStatus.ACCEPTED_PASS if passed else ChapterStatus.ACCEPTED_FAIL
    if draft.provisional and passed:
        status = ChapterStatus.PROVISIONAL

    return ChapterAuditReport(
        chapter_id=chapter_id,
        status=status,
        rubric=rubric,
        hard_fail_gates=gates,
        errors=list(deterministic_errors),
        findings=findings,
        scored=True,
        llm_anchors=llm_anchors,
    )
