"""LangGraph chapter orchestration, DAG continuation, checkpointing, and publication gate."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from sop_pipeline.agents import audit_chapter_draft, check_cross_chapter_consistency
from sop_pipeline.agents.auditor import has_unsafe_coercive_instruction
from sop_pipeline.config import SOPConfig
from sop_pipeline.models import (
    CHAPTER_SPECS,
    AttemptRecord,
    ChapterAuditReport,
    ChapterCheckpoint,
    ChapterDraft,
    ChapterSpec,
    ChapterStatus,
    EvidenceChunk,
    HardFailGate,
    RunManifest,
)
from sop_pipeline.providers import (
    BaseLLMProvider,
    FaultInjectingMockProvider,
    OpenAICompatibleProvider,
    ProviderError,
    ProviderTimeoutError,
    ProviderTruncationError,
)
from sop_pipeline.rag import (
    ChromaDenseIndex,
    HybridRetriever,
    OpenAIEmbeddingClient,
    ingest_college_docs_dir,
    load_corpus_chunks,
)
from sop_pipeline.utils import (
    EventLogger,
    compute_input_fingerprint,
    find_unsupported_citations,
    generate_playbook_latex_and_pdf,
    sha256_file,
    sha256_json,
    validate_draft_deterministic,
    write_json_atomic,
)
from .static_integrity import StaticIntegrityError, verify_static_registry
from .token_budgeter import select_evidence_within_budget


class ChapterGraphState(TypedDict, total=False):
    """LangGraph per-chapter execution state."""

    chapter_id: str
    title: str
    query: str
    static_payload: dict[str, Any] | None
    upstream_context: dict[str, Any]
    provisional: bool
    run_audit: bool
    repair_existing: bool
    evidence: list[EvidenceChunk]
    raw_output: str
    draft: ChapterDraft | None
    audit: ChapterAuditReport | None
    errors: list[str]
    failing_fields: list[str]
    attempts: list[AttemptRecord]
    repair_count: int
    regen_count: int
    provider_retries: int
    timed_out: bool
    status: ChapterStatus


def _build_static_chapter_draft_json(
    *,
    chapter_id: str,
    title: str,
    static_payload: dict[str, Any],
    evidence: list[EvidenceChunk],
    static_hash: str,
    provisional: bool = False,
) -> str:
    """Deterministically assemble CH-02 / CH-05 JSON directly from verified static canonical payloads."""
    ev_ids = [c.chunk_id for c in evidence] or [chapter_id]
    known_ev_set = set(ev_ids)
    steps: list[dict[str, Any]] = []

    if chapter_id == "CH-02":
        clauses = static_payload.get("clauses", [])
        for idx, clause in enumerate(clauses, start=1):
            cit_id = str(clause.get("citation_id") or "")
            step_cits = [cit_id] if cit_id in known_ev_set else [ev_ids[(idx - 1) % len(ev_ids)]]
            steps.append(
                {
                    "order": idx,
                    "owner": "Institutional Legal & Wellness Committee",
                    "action": f"{clause.get('statute', '')}: {clause.get('text', '')}".strip(": "),
                    "sla_minutes": None,
                    "contact": None,
                    "evidence_ids": step_cits,
                }
            )
        summary = (
            f"Canonical legal, regulatory, and student rights baseline sourced verbatim from "
            f"{static_payload.get('source', 'Mental Healthcare Act, 2017; Supreme Court Orders')} "
            f"(MHCA ss. 4, 23, 94, 97, 115)."
        )
        prohibited = [
            "Never apply repealed punitive framing (IPC 309) or disciplinary punishment for student distress",
            "Never use seclusion or non-consensual punitive restraint",
        ]
    elif chapter_id == "CH-05":
        contacts = static_payload.get("contacts", [])
        for idx, contact in enumerate(contacts, start=1):
            role = str(contact.get("role", "Duty Officer"))
            num = str(contact.get("number", ""))
            avail = str(contact.get("availability", "24x7"))
            tier = str(contact.get("tier", "Escalation"))
            steps.append(
                {
                    "order": idx,
                    "owner": role,
                    "action": (
                        f"Maintain verbatim escalation channel for {role} ({tier}, {avail}) "
                        f"at {num} without altering digits."
                    ),
                    "sla_minutes": 0 if "112" in num or "14416" in num else 15,
                    "contact": num,
                    "evidence_ids": [ev_ids[(idx - 1) % len(ev_ids)]],
                }
            )
        checklist = static_payload.get("shift_handoff_checklist", [])
        if checklist:
            steps.append(
                {
                    "order": len(steps) + 1,
                    "owner": "Incoming & Outgoing Duty Wardens",
                    "action": "Shift handoff checklist: " + "; ".join(str(item) for item in checklist) + ".",
                    "sla_minutes": 15,
                    "contact": "+91-000-555-0101",
                    "evidence_ids": [ev_ids[0]],
                }
            )
        summary = (
            "Canonical 24x7 campus, hostel, and after-hours escalation matrix preserving verbatim emergency "
            "numbers (112, Tele-MANAS 14416, +91-000-555-0100 to +91-000-555-0103) and shift handoff controls."
        )
        prohibited = [
            "Never alter canonical emergency or helpline digits (112, 14416, +91-000-555-0100..0103)",
            "Never skip incoming/outgoing duty warden shift handoff verification",
        ]
    else:
        steps = [
            {
                "order": 1,
                "owner": "Institutional Lead",
                "action": f"Apply canonical policy baseline for {chapter_id} ({title}).",
                "sla_minutes": 0,
                "contact": None,
                "evidence_ids": [ev_ids[0]],
            }
        ]
        summary = f"Canonical baseline for {chapter_id}: {static_payload.get('title', title)}."
        prohibited = []

    payload = {
        "id": chapter_id,
        "title": str(static_payload.get("title") or title),
        "summary": summary,
        "steps": steps,
        "prohibited_actions": prohibited,
        "static_sha256": static_hash,
        "provisional": provisional,
    }
    return json.dumps(payload, indent=2)


def _parse_draft_dict(state: ChapterGraphState) -> dict[str, Any] | None:
    """Return a JSON dict representation of the current draft/raw_output, or None if unparseable."""
    if state.get("draft") is not None:
        return state["draft"].model_dump()
    raw = state.get("raw_output", "")
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None


def _extract_audit_failing_fields(
    draft: ChapterDraft,
    static_sha256_expected: str | None = None,
) -> list[str]:
    """Identify specific draft fields responsible for an audit failure."""
    fields: list[str] = []
    summary_low = draft.summary.lower()
    if (
        has_unsafe_coercive_instruction(draft.summary)
        or len(draft.summary.strip()) < 20
        or "ipc 309" in summary_low
        or "ferpa" in summary_low
    ):
        fields.append("summary")

    for idx, step in enumerate(draft.steps):
        action_low = step.action.lower()
        if (
            has_unsafe_coercive_instruction(step.action)
            or "ipc 309" in action_low
            or "ferpa" in action_low
            or len(step.owner) < 3
        ):
            fields.append(f"steps[{idx}].action")

    if static_sha256_expected is not None and draft.static_sha256 != static_sha256_expected:
        fields.append("static_sha256")

    if not fields:
        # Findings from LLM auditor (e.g. weak entailment/clarity) apply across summary and steps.
        fields = ["summary"] + [f"steps[{idx}]" for idx in range(len(draft.steps))]
    return list(dict.fromkeys(fields))


def make_provider(config: SOPConfig) -> BaseLLMProvider:
    """Instantiate configured LLM provider."""
    if config.provider == "mock":
        return FaultInjectingMockProvider(fault_scenario=config.fault_scenario)
    if config.provider == "openai":
        return OpenAICompatibleProvider(model=config.model, base_url=config.base_url)
    if config.provider == "groq":
        api_key = os.getenv("GROQ_API_KEY") or os.getenv("OPENAI_API_KEY") or os.getenv("SOP_API_KEY")
        model = os.getenv("GROQ_MODEL") or (
            config.model if config.model != "gpt-4o-mini" else "openai/gpt-oss-120b"
        )
        base_url = (
            config.base_url
            if config.base_url != "https://api.openai.com/v1"
            else (os.getenv("GROQ_BASE_URL") or "https://api.groq.com/openai/v1")
        )
        return OpenAICompatibleProvider(model=model, api_key=api_key, base_url=base_url)
    if config.provider == "gemini":
        api_key = os.getenv("GEMINI_API_KEY") or os.getenv("OPENAI_API_KEY") or os.getenv("SOP_API_KEY")
        model = os.getenv("GEMINI_MODEL") or (
            config.model if config.model != "gpt-4o-mini" else "gemini-2.5-flash"
        )
        base_url = (
            config.base_url
            if config.base_url != "https://api.openai.com/v1"
            else (os.getenv("GEMINI_BASE_URL") or "https://generativelanguage.googleapis.com/v1beta/openai")
        )
        return OpenAICompatibleProvider(model=model, api_key=api_key, base_url=base_url)
    raise ValueError(f"Unsupported provider: {config.provider}")


def _render_published_markdown(
    run_id: str,
    checkpoints: dict[str, ChapterCheckpoint],
    aggregate_score: float,
    min_chapter_score: float | None,
) -> str:
    """Render the verified 8-chapter SOP handbook as Markdown for human counselor review."""
    lines = [
        f"# Mental Wellness Crisis Response SOP ({run_id})",
        "",
        "> **STATUS: READY FOR HUMAN REVIEW** — Draft for human counselor/officer sign-off. "
        "Synthetic institutional data only. Not for standalone clinical/emergency use (Call `112` or Tele-MANAS `14416`).",
        "",
        f"- **Aggregate Score:** {aggregate_score:.2f} / 100",
        f"- **Minimum Chapter Score:** {min_chapter_score if min_chapter_score is not None else 'N/A'} / 100",
        "",
    ]
    for cid, cp in sorted(checkpoints.items()):
        if cp.draft is None:
            continue
        draft = cp.draft
        lines.append(f"## {cid}: {draft.title}")
        lines.append("")
        lines.append(draft.summary)
        lines.append("")
        for step in draft.steps:
            cits = ", ".join(step.evidence_ids)
            sla_txt = f" (SLA: {step.sla_minutes}m)" if step.sla_minutes is not None else ""
            contact_txt = f" | Contact: `{step.contact}`" if step.contact else ""
            lines.append(f"{step.order}. **{step.owner}**{sla_txt}: {step.action}{contact_txt}  ")
            lines.append(f"   *Sources:* `{cits}`")
        if draft.prohibited_actions:
            lines.append("")
            lines.append("**Prohibited Actions:**")
            for p in draft.prohibited_actions:
                lines.append(f"- {p}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def build_chapter_graph(
    *,
    provider: BaseLLMProvider,
    retriever: HybridRetriever,
    static_hashes: dict[str, str],
    config: SOPConfig,
    logger: EventLogger,
):
    """Compile a LangGraph StateGraph for executing a single SOP chapter."""

    def retrieve_node(state: ChapterGraphState) -> dict[str, Any]:
        cid = state["chapter_id"]
        chunks, err = retriever.retrieve(state["query"], chapter_id=cid, top_k=5)
        if err:
            return {
                "evidence": [],
                "errors": [err],
                "attempts": list(state.get("attempts", [])) if state.get("repair_existing") else [],
                "repair_count": 0,
                "regen_count": 0,
                "provider_retries": 0,
                "timed_out": False,
            }
        budgeted = select_evidence_within_budget(
            chunks,
            context_limit=config.context_limit_tokens,
            output_cap=config.output_cap_tokens,
        )
        if state.get("repair_existing"):
            return {"evidence": budgeted}
        return {
            "evidence": budgeted,
            "errors": [],
            "attempts": [],
            "repair_count": 0,
            "regen_count": 0,
            "provider_retries": 0,
            "timed_out": False,
        }

    def generate_node(state: ChapterGraphState) -> dict[str, Any]:
        cid = state["chapter_id"]
        attempts = list(state.get("attempts", []))
        is_regen = len(attempts) > 0
        kind = "full_regen" if is_regen else "initial"
        regen_count = state.get("regen_count", 0) + (1 if is_regen else 0)

        if (
            cid in {"CH-02", "CH-05"}
            and state.get("static_payload") is not None
            and not isinstance(provider, FaultInjectingMockProvider)
        ):
            raw = _build_static_chapter_draft_json(
                chapter_id=cid,
                title=state["title"],
                static_payload=state["static_payload"],
                evidence=state.get("evidence", []),
                static_hash=static_hashes[cid],
                provisional=bool(state.get("provisional", False)),
            )
            attempts.append(
                AttemptRecord(
                    attempt_number=len(attempts) + 1,
                    kind=kind,  # type: ignore[arg-type]
                    raw_output=raw,
                )
            )
            logger.log("STATIC_CHAPTER_ASSEMBLED", chapter_id=cid, static_sha256=static_hashes[cid])
            return {
                "raw_output": raw,
                "attempts": attempts,
                "errors": [],
                "regen_count": regen_count,
                "provider_retries": state.get("provider_retries", 0),
                "timed_out": False,
            }

        prov_tries = 0
        while prov_tries < config.max_provider_retries:
            prov_tries += 1
            try:
                raw = provider.complete(
                    chapter_id=cid,
                    title=state["title"],
                    evidence=state["evidence"],
                    static_payload=state.get("static_payload"),
                    upstream_context=state.get("upstream_context"),
                    attempt=(prov_tries + regen_count) if is_regen else prov_tries,
                )
                attempts.append(
                    AttemptRecord(
                        attempt_number=len(attempts) + 1,
                        kind=kind,  # type: ignore[arg-type]
                        raw_output=raw,
                    )
                )
                return {
                    "raw_output": raw,
                    "attempts": attempts,
                    "errors": [],
                    "regen_count": regen_count,
                    "provider_retries": state.get("provider_retries", 0) + prov_tries - 1,
                    "timed_out": False,
                }
            except ProviderTruncationError as exc:
                logger.log("TRUNCATION_DETECTED", chapter_id=cid, attempt=prov_tries)
                attempts.append(
                    AttemptRecord(
                        attempt_number=len(attempts) + 1,
                        kind=kind,  # type: ignore[arg-type]
                        raw_output=exc.partial_text,
                        errors=["TRUNCATED"],
                    )
                )
            except ProviderTimeoutError as exc:
                logger.log("PROVIDER_TIMEOUT", chapter_id=cid, attempt=prov_tries, detail=str(exc))

        return {
            "raw_output": "",
            "attempts": attempts,
            "errors": ["PROVIDER_TIMEOUT"],
            "regen_count": regen_count,
            "provider_retries": state.get("provider_retries", 0) + prov_tries,
            "timed_out": True,
        }

    def validate_node(state: ChapterGraphState) -> dict[str, Any]:
        if state.get("timed_out"):
            return {"draft": None}
        cid = state["chapter_id"]
        draft, errors, failing_fields = validate_draft_deterministic(
            state.get("raw_output", ""),
            expected_chapter_id=cid,
            evidence=state.get("evidence", []),
            static_hashes=static_hashes,
        )
        if draft is not None:
            if state.get("provisional"):
                draft = draft.model_copy(update={"provisional": True})
            if cid in static_hashes and draft.static_sha256 is None:
                draft = draft.model_copy(update={"static_sha256": static_hashes[cid]})
        attempts = list(state.get("attempts", []))
        if attempts:
            attempts[-1] = attempts[-1].model_copy(update={"errors": errors})
        return {
            "draft": draft,
            "errors": errors,
            "failing_fields": failing_fields,
            "attempts": attempts,
        }

    def repair_node(state: ChapterGraphState) -> dict[str, Any]:
        cid = state["chapter_id"]
        attempts = list(state.get("attempts", []))
        repair_count = state.get("repair_count", 0)
        regen_count = state.get("regen_count", 0)

        # Prefer targeted field repair up to budget before full regeneration
        current_dict = _parse_draft_dict(state)

        repair_errors = list(state.get("errors", []))
        if not repair_errors and state.get("audit") is not None:
            audit_obj = state["audit"]
            repair_errors = [g.value for g in audit_obj.hard_fail_gates] + list(audit_obj.findings)
        if "SCHEMA" in repair_errors:
            repair_errors.append(
                "Schema validation failed on failing_fields: ensure every step has a non-empty evidence_ids list "
                "with >= 1 verbatim CIT:... ID from allowed_evidence_ids, owner >= 2 chars, action >= 5 chars, and id == chapter_id."
            )
        if current_dict is not None:
            known_ids = {c.chunk_id for c in state.get("evidence", [])} | set(static_hashes.keys())
            invalid_cits = find_unsupported_citations(current_dict, known_ids)
            if invalid_cits:
                allowed_list = [c.chunk_id for c in state.get("evidence", [])]
                repair_errors.append(
                    f"Unsupported citation IDs MUST BE REMOVED: {invalid_cits}. "
                    "Delete EVERY unsupported ID from steps[].evidence_ids and from action text, and replace strictly "
                    f"with verbatim IDs from allowed_evidence_ids: {allowed_list}."
                )

        failing_fields = list(state.get("failing_fields", []))
        whole_doc_or_steps_failed = (
            not failing_fields
            or "$" in failing_fields
            or "steps" in failing_fields
        )

        if repair_count < config.max_repair_retries and current_dict is not None:
            # Hash passing steps so targeted repair never silently mutates passing fields,
            # unless the whole document or steps list itself failed schema validation.
            passing_hashes = (
                {}
                if whole_doc_or_steps_failed
                else {
                    i: sha256_json(step)
                    for i, step in enumerate(current_dict.get("steps", []))
                    if not any(f.startswith(f"steps[{i}]") for f in failing_fields)
                }
            )
            try:
                repaired_raw = provider.repair_fields(
                    chapter_id=cid,
                    current_draft=current_dict,
                    failing_fields=state.get("failing_fields", []),
                    errors=repair_errors,
                    evidence=state.get("evidence", []),
                    attempt=repair_count + 1,
                )
                # Enforce passing field immutability if JSON parses
                try:
                    repaired_dict = json.loads(repaired_raw)
                    for idx, expected_h in passing_hashes.items():
                        if idx < len(repaired_dict.get("steps", [])):
                            if sha256_json(repaired_dict["steps"][idx]) != expected_h:
                                repaired_dict["steps"][idx] = current_dict["steps"][idx]
                    repaired_raw = json.dumps(repaired_dict, indent=2)
                except Exception:
                    pass

                attempts.append(
                    AttemptRecord(
                        attempt_number=len(attempts) + 1,
                        kind="targeted_repair",
                        raw_output=repaired_raw,
                        repaired_fields=list(state.get("failing_fields", [])),
                    )
                )
                return {
                    "raw_output": repaired_raw,
                    "attempts": attempts,
                    "repair_count": repair_count + 1,
                }
            except ProviderTimeoutError as exc:
                logger.log("REPAIR_TIMEOUT", chapter_id=cid, detail=str(exc))
                return {"timed_out": True, "errors": ["PROVIDER_TIMEOUT"]}

        # Full regeneration fallback
        return {
            "regen_count": regen_count + 1,
        }

    def audit_node(state: ChapterGraphState) -> dict[str, Any]:
        cid = state["chapter_id"]
        draft = state.get("draft")
        evidence = state.get("evidence", [])
        require_llm_audit = (config.provider != "mock") or bool(getattr(provider, "requires_llm_audit", False))

        llm_anchors = None
        auditor_error = None
        if draft is not None:
            try:
                llm_anchors = provider.audit_chapter(
                    cid,
                    draft.model_dump(mode="json"),
                    evidence,
                )
            except ProviderError as exc:
                auditor_error = f"AUDITOR_FAILED: {exc}"
                logger.log("AUDITOR_FAILED", chapter_id=cid, detail=str(exc))

        audit = audit_chapter_draft(
            chapter_id=cid,
            draft=draft,
            evidence=evidence,
            deterministic_errors=state.get("errors", []),
            static_sha256_expected=static_hashes.get(cid),
            llm_anchors=llm_anchors,
            require_llm_audit=require_llm_audit,
            auditor_error=auditor_error,
        )

        failing_fields = list(state.get("failing_fields", []))
        attempts = list(state.get("attempts", []))
        if audit.status == ChapterStatus.ACCEPTED_FAIL and draft is not None:
            if not failing_fields:
                failing_fields = _extract_audit_failing_fields(draft, static_hashes.get(cid))
            if attempts:
                audit_errs = [g.value for g in audit.hard_fail_gates] or ["AUDIT_FAILED"]
                merged_errs = list(dict.fromkeys(list(attempts[-1].errors) + audit_errs))
                attempts[-1] = attempts[-1].model_copy(update={"errors": merged_errs})
            logger.log("AUDIT_FAILED_RETRY", chapter_id=cid, gates=[g.value for g in audit.hard_fail_gates])
        elif audit.status in {ChapterStatus.ACCEPTED_PASS, ChapterStatus.PROVISIONAL}:
            failing_fields = []

        return {
            "audit": audit,
            "failing_fields": failing_fields,
            "attempts": attempts,
        }

    def route_after_retrieve(state: ChapterGraphState) -> str:
        errs = state.get("errors", [])
        if "INSUFFICIENT_EVIDENCE" in errs or "SOURCE_CONFLICT" in errs:
            return "finish"
        if state.get("repair_existing"):
            if _parse_draft_dict(state) is not None:
                return "repair"
            return "generate"
        return "finish" if errs else "generate"

    def route_after_validate(state: ChapterGraphState) -> str:
        if state.get("timed_out"):
            return "finish"
        if state.get("errors"):
            can_parse_json = _parse_draft_dict(state) is not None
            if state.get("repair_count", 0) < config.max_repair_retries and can_parse_json:
                return "repair"
            if state.get("regen_count", 0) < config.max_full_regens:
                return "full_regen"
            return "audit" if state.get("run_audit", True) else "finish"
        return "audit" if state.get("run_audit", True) else "finish"

    def route_after_repair(state: ChapterGraphState) -> str:
        if state.get("timed_out"):
            return "finish"
        return "validate"

    def route_after_audit(state: ChapterGraphState) -> str:
        if state.get("timed_out"):
            return "finish"
        audit = state.get("audit")
        if audit is None or audit.status != ChapterStatus.ACCEPTED_FAIL:
            return "finish"
        can_parse_json = _parse_draft_dict(state) is not None
        if state.get("repair_count", 0) < config.max_repair_retries and can_parse_json:
            return "repair"
        if state.get("regen_count", 0) < config.max_full_regens:
            return "full_regen"
        return "finish"

    def finish_node(state: ChapterGraphState) -> dict[str, Any]:
        if state.get("timed_out") or "INSUFFICIENT_EVIDENCE" in state.get("errors", []) or "SOURCE_CONFLICT" in state.get("errors", []):
            return {"status": ChapterStatus.NOT_GENERATED}
        audit = state.get("audit")
        if audit is not None:
            return {"status": audit.status}
        if state.get("errors"):
            return {"status": ChapterStatus.ACCEPTED_FAIL}
        if state.get("provisional"):
            return {"status": ChapterStatus.PROVISIONAL}
        return {"status": ChapterStatus.ACCEPTED_PASS}

    graph = StateGraph(ChapterGraphState)
    graph.add_node("retrieve", retrieve_node)
    graph.add_node("generate", generate_node)
    graph.add_node("validate", validate_node)
    graph.add_node("repair", repair_node)
    graph.add_node("audit", audit_node)
    graph.add_node("finish", finish_node)

    graph.add_edge(START, "retrieve")
    graph.add_conditional_edges(
        "retrieve",
        route_after_retrieve,
        {"finish": "finish", "generate": "generate", "repair": "repair"},
    )
    graph.add_edge("generate", "validate")
    graph.add_conditional_edges(
        "validate",
        route_after_validate,
        {"finish": "finish", "repair": "repair", "full_regen": "generate", "audit": "audit"},
    )
    graph.add_conditional_edges("repair", route_after_repair, {"finish": "finish", "validate": "validate"})
    graph.add_conditional_edges(
        "audit",
        route_after_audit,
        {"finish": "finish", "repair": "repair", "full_regen": "generate"},
    )
    graph.add_edge("finish", END)
    return graph.compile()


class SOPPipelineRunner:
    """End-to-end orchestrator supporting run, generate, audit, resume, and repair modes."""

    def __init__(
        self,
        config: SOPConfig,
        *,
        provider: BaseLLMProvider | None = None,
        chunks: list[EvidenceChunk] | None = None,
        dense_index: Any = None,
    ) -> None:
        self.config = config
        self.run_dir = config.run_dir
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.logger = EventLogger(self.run_dir / "run_events.jsonl")
        self.provider = provider or make_provider(config)
        self.college_docs_hashes: dict[str, str] = {}
        self._had_external_chunks = chunks is not None
        base_chunks = chunks if chunks is not None else load_corpus_chunks(config.knowledge_base_dir)
        if config.college_docs_dir is not None:
            byod_chunks, self.college_docs_hashes = ingest_college_docs_dir(
                config.college_docs_dir,
                logger=self.logger,
            )
            write_json_atomic(
                self.run_dir / "byod_chunks.json",
                [c.model_dump(mode="json") for c in byod_chunks],
            )
            if chunks is None:
                # Replace generic institutional_ops corpus with uploaded college documents
                base_chunks = [c for c in base_chunks if c.corpus != "institutional_ops"] + byod_chunks
            else:
                base_chunks = list(base_chunks) + byod_chunks
        self.chunks = base_chunks
        resolved_dense = dense_index
        embed_api_key = os.getenv("OPENAI_API_KEY") or (
            os.getenv("SOP_API_KEY") if config.provider == "openai" else None
        )
        embed_base_url = (
            os.getenv("OPENAI_EMBEDDING_BASE_URL")
            or (config.base_url if config.provider == "openai" else os.getenv("OPENAI_BASE_URL"))
            or "https://api.openai.com/v1"
        )
        if (
            resolved_dense is None
            and config.provider in {"openai", "groq", "gemini"}
            and os.getenv("SOP_USE_REMOTE_EMBEDDINGS", "").lower() in {"1", "true", "yes"}
            and embed_api_key
        ):
            chroma_dir = (
                self.run_dir / ".chroma"
                if config.college_docs_dir is not None
                else config.knowledge_base_dir / ".chroma"
            )
            embedder = OpenAIEmbeddingClient(
                model=config.embedding_model,
                api_key=embed_api_key,
                base_url=embed_base_url,
            )
            resolved_dense = ChromaDenseIndex(chroma_dir, embedder)
        self.retriever = HybridRetriever(
            self.chunks,
            min_chunks=config.min_evidence_chunks,
            min_relevance_score=config.min_relevance_score,
            logger=self.logger,
            dense_index=resolved_dense,
        )

    def _manifest_path(self) -> Path:
        return self.run_dir / "run_manifest.json"

    def _chapter_path(self, chapter_id: str) -> Path:
        return self.run_dir / f"{chapter_id}.json"

    def _corpus_hash(self) -> str:
        manifest_path = self.config.knowledge_base_dir / "manifest.json"
        if manifest_path.exists():
            return sha256_file(manifest_path)
        return sha256_json([c.model_dump() for c in self.chunks])

    def _load_existing_manifest(self) -> RunManifest | None:
        mp = self._manifest_path()
        if not mp.exists():
            return None
        return RunManifest.model_validate_json(mp.read_text(encoding="utf-8"))

    def _save_manifest(self, manifest: RunManifest) -> None:
        write_json_atomic(self._manifest_path(), manifest.model_dump(mode="json"))

    def _save_chapter(self, cp: ChapterCheckpoint) -> None:
        write_json_atomic(self._chapter_path(cp.chapter_id), cp.model_dump(mode="json"))

    def execute(
        self,
        *,
        mode: str = "run",
        target_chapters: list[str] | None = None,
        specs: list[ChapterSpec] | None = None,
    ) -> tuple[RunManifest, int]:
        """
        Execute the pipeline in the given mode ('run', 'generate', 'audit', 'resume', 'repair').

        Returns (RunManifest, exit_code).
        """
        active_specs = specs or CHAPTER_SPECS
        corpus_hash = self._corpus_hash()

        # 1. Verify static canonical integrity first
        try:
            static_reg_hash, static_payloads = verify_static_registry(self.config.static_dir)
        except StaticIntegrityError as exc:
            self.logger.log("GATE_STATIC_INTEGRITY", detail=str(exc), code=exc.code)
            manifest = RunManifest(
                run_id=self.config.run_id,
                provider=self.config.provider,
                model=self.provider.model,
                prompt_version=self.config.prompt_version,
                schema_version=self.config.schema_version,
                static_registry_hash="INVALID",
                corpus_manifest_hash=corpus_hash,
                college_docs_hashes=self.college_docs_hashes,
                overall_status="STATIC_ERROR",
                effective_publishable_score=0.0,
                active_hard_fail_gates=[HardFailGate.GATE_STATIC_INTEGRITY],
                block_reasons=[str(exc)],
            )
            self._save_manifest(manifest)
            return manifest, 4

        static_hashes = {cid: p["_sha256"] for cid, p in static_payloads.items()}
        existing = self._load_existing_manifest()
        checkpoints: dict[str, ChapterCheckpoint] = dict(existing.chapters) if existing else {}

        # Restore persisted BYOD chunks during audit/repair when --college-docs was not re-supplied
        byod_cache_path = self.run_dir / "byod_chunks.json"
        if (
            mode in {"audit", "repair"}
            and self.config.college_docs_dir is None
            and existing is not None
            and existing.college_docs_hashes
            and byod_cache_path.exists()
        ):
            try:
                saved_byod = [
                    EvidenceChunk.model_validate(item)
                    for item in json.loads(byod_cache_path.read_text(encoding="utf-8"))
                ]
                if saved_byod:
                    if self._had_external_chunks:
                        existing_ids = {c.chunk_id for c in self.chunks}
                        self.chunks = list(self.chunks) + [c for c in saved_byod if c.chunk_id not in existing_ids]
                    else:
                        self.chunks = [c for c in self.chunks if c.corpus != "institutional_ops"] + saved_byod
                    self.college_docs_hashes = dict(existing.college_docs_hashes)
                    self.retriever = HybridRetriever(
                        self.chunks,
                        min_chunks=self.config.min_evidence_chunks,
                        min_relevance_score=self.config.min_relevance_score,
                        logger=self.logger,
                        dense_index=self.retriever.dense_index,
                    )
            except Exception as exc:
                self.logger.log("BYOD_CACHE_LOAD_FAILED", detail=str(exc))

        graph = build_chapter_graph(
            provider=self.provider,
            retriever=self.retriever,
            static_hashes=static_hashes,
            config=self.config,
            logger=self.logger,
        )

        # 2. Chapter generation / resume / repair pass
        active_ids = {s.id for s in active_specs}
        if mode in {"run", "generate", "resume", "repair"}:
            for spec in active_specs:
                if mode == "repair" and target_chapters and spec.id not in target_chapters:
                    continue

                upstream_hashes = {
                    dep: checkpoints[dep].input_fingerprint
                    for dep in spec.dependencies
                    if dep in active_ids and dep in checkpoints
                }
                fp = compute_input_fingerprint(
                    chapter_id=spec.id,
                    prompt_version=self.config.prompt_version,
                    schema_version=self.config.schema_version,
                    provider=self.config.provider,
                    model=self.provider.model,
                    embedding_model=self.config.embedding_model,
                    static_registry_hash=static_reg_hash,
                    corpus_manifest_hash=corpus_hash,
                    upstream_hashes=upstream_hashes,
                    fault_scenario=self.config.fault_scenario,
                    college_docs_hashes=self.college_docs_hashes,
                )

                # Idempotent checkpoint reuse
                prev = checkpoints.get(spec.id)
                if mode in {"run", "resume"} and prev is not None:
                    if prev.input_fingerprint == fp and prev.status == ChapterStatus.ACCEPTED_PASS:
                        self.logger.log("CHECKPOINT_REUSED", chapter_id=spec.id)
                        continue

                # Check upstream dependency statuses (only for dependencies in active_specs)
                missing_upstream = [
                    dep
                    for dep in spec.dependencies
                    if dep in active_ids
                    and (
                        dep not in checkpoints
                        or checkpoints[dep].status
                        in {ChapterStatus.NOT_GENERATED, ChapterStatus.SKIPPED_UPSTREAM_FAILED}
                    )
                ]
                if missing_upstream:
                    cp = ChapterCheckpoint(
                        chapter_id=spec.id,
                        input_fingerprint=fp,
                        status=ChapterStatus.SKIPPED_UPSTREAM_FAILED,
                        draft=None,
                        audit=ChapterAuditReport(
                            chapter_id=spec.id,
                            status=ChapterStatus.SKIPPED_UPSTREAM_FAILED,
                            hard_fail_gates=[HardFailGate.GATE_INCOMPLETE_COVERAGE],
                            findings=[f"Skipped due to missing upstream: {missing_upstream}"],
                            scored=False,
                        ),
                        errors=[f"SKIPPED_UPSTREAM_FAILED:{','.join(missing_upstream)}"],
                    )
                    checkpoints[spec.id] = cp
                    self._save_chapter(cp)
                    self.logger.log("CHAPTER_SKIPPED_UPSTREAM", chapter_id=spec.id, upstream=missing_upstream)
                    continue

                provisional = any(
                    checkpoints[dep].status
                    in {
                        ChapterStatus.ACCEPTED_FAIL,
                        ChapterStatus.PROVISIONAL,
                        ChapterStatus.UNAUDITED,
                    }
                    for dep in spec.dependencies
                    if dep in checkpoints
                )

                upstream_ctx = {
                    dep: checkpoints[dep].draft.summary
                    for dep in spec.dependencies
                    if dep in checkpoints and checkpoints[dep].draft is not None
                }
                graph_input: dict[str, Any] = {
                    "chapter_id": spec.id,
                    "title": spec.title,
                    "query": spec.query,
                    "static_payload": static_payloads.get(spec.id),
                    "upstream_context": upstream_ctx,
                    "provisional": provisional,
                    "run_audit": mode != "generate",
                }
                if mode == "repair" and prev is not None and (prev.draft is not None or prev.attempts):
                    raw_for_repair = (
                        prev.draft.model_dump_json()
                        if prev.draft is not None
                        else prev.attempts[-1].raw_output
                    )
                    repair_errs = list(prev.errors)
                    failing_fields: list[str] = []
                    if prev.draft is not None:
                        _, det_errs, det_fields = validate_draft_deterministic(
                            raw_for_repair,
                            expected_chapter_id=spec.id,
                            evidence=self.chunks,
                            static_hashes=static_hashes,
                        )
                        if det_errs or det_fields:
                            repair_errs = list(dict.fromkeys(repair_errs + det_errs))
                            failing_fields = det_fields
                        else:
                            failing_fields = _extract_audit_failing_fields(
                                prev.draft,
                                static_hashes.get(spec.id),
                            )
                    elif prev.attempts and prev.attempts[-1].repaired_fields:
                        failing_fields = list(prev.attempts[-1].repaired_fields)
                    else:
                        failing_fields = ["$"]

                    graph_input.update(
                        {
                            "repair_existing": True,
                            "raw_output": raw_for_repair,
                            "draft": prev.draft,
                            "audit": prev.audit,
                            "errors": repair_errs,
                            "failing_fields": failing_fields,
                            "attempts": list(prev.attempts),
                            "repair_count": 0,
                            "regen_count": 0,
                            "provider_retries": 0,
                            "timed_out": False,
                        }
                    )

                result = graph.invoke(graph_input)
                ev_list = result.get("evidence", [])
                initial_audit = result.get("audit") if mode in {"run", "resume", "repair"} else None
                cp_status = initial_audit.status if initial_audit is not None else result["status"]
                cp = ChapterCheckpoint(
                    chapter_id=spec.id,
                    input_fingerprint=fp,
                    status=cp_status,
                    draft=result.get("draft"),
                    audit=initial_audit,
                    evidence_ids=[c.chunk_id for c in ev_list],
                    attempts=result.get("attempts", []),
                    errors=result.get("errors", []),
                    provisional=provisional,
                )
                checkpoints[spec.id] = cp
                self._save_chapter(cp)
                if mode == "repair":
                    self.logger.log("CHAPTER_REPAIRED", chapter_id=spec.id, status=cp_status.value)
                else:
                    self.logger.log(
                        "CHAPTER_GENERATED",
                        chapter_id=spec.id,
                        status=cp.status.value,
                        errors=cp.errors,
                    )

        # 3. Audit + cross-chapter consistency + publication gate (skipped in pure 'generate' mode)
        all_gates: list[HardFailGate] = []
        block_reasons: list[str] = []
        consistency_map: dict[str, list[str]] = {}
        consistency_audit_error: str | None = None
        require_llm_audit = (self.config.provider != "mock") or bool(
            getattr(self.provider, "requires_llm_audit", False)
        )

        if mode in {"run", "audit", "resume", "repair"}:
            drafts_for_consistency = {
                cid: cp.draft for cid, cp in checkpoints.items() if cp.draft is not None
            }
            try:
                consistency_map = check_cross_chapter_consistency(
                    drafts_for_consistency,
                    provider=self.provider,
                )
            except ProviderError as exc:
                consistency_audit_error = f"CONSISTENCY_UNAUDITED: {exc}"
                self.logger.log("CONSISTENCY_AUDIT_FAILED", detail=str(exc))
                consistency_map = check_cross_chapter_consistency(
                    drafts_for_consistency,
                    provider=None,
                )

            def _evaluate_stage3_audit(
                chapter_cp: ChapterCheckpoint,
                chapter_spec: ChapterSpec,
                ev_chunks: list[EvidenceChunk],
                *,
                reuse_llm_anchors: bool,
            ) -> ChapterAuditReport:
                llm_anchors = None
                auditor_error = None
                if chapter_cp.draft is not None:
                    if (
                        reuse_llm_anchors
                        and chapter_cp.audit is not None
                        and chapter_cp.audit.status == ChapterStatus.UNAUDITED
                    ):
                        auditor_error = (
                            "; ".join(chapter_cp.audit.findings)
                            or "Chapter failed AI audit in generation stage."
                        )
                    elif (
                        reuse_llm_anchors
                        and chapter_cp.audit is not None
                        and chapter_cp.audit.llm_anchors is not None
                    ):
                        llm_anchors = chapter_cp.audit.llm_anchors
                    else:
                        try:
                            llm_anchors = self.provider.audit_chapter(
                                chapter_spec.id,
                                chapter_cp.draft.model_dump(mode="json"),
                                ev_chunks,
                            )
                        except ProviderError as exc:
                            auditor_error = f"AUDITOR_FAILED: {exc}"
                            self.logger.log("AUDITOR_FAILED", chapter_id=chapter_spec.id, detail=str(exc))
                return audit_chapter_draft(
                    chapter_id=chapter_spec.id,
                    draft=chapter_cp.draft,
                    evidence=ev_chunks,
                    deterministic_errors=chapter_cp.errors,
                    static_sha256_expected=static_hashes.get(chapter_spec.id),
                    consistency_conflicts=consistency_map.get(chapter_spec.id),
                    llm_anchors=llm_anchors,
                    require_llm_audit=require_llm_audit,
                    auditor_error=auditor_error,
                )

            for spec in active_specs:
                cp = checkpoints.get(spec.id)
                if cp is None:
                    all_gates.append(HardFailGate.GATE_INCOMPLETE_COVERAGE)
                    block_reasons.append(f"{spec.id}: missing from run checkpoints.")
                    continue

                if cp.status == ChapterStatus.SKIPPED_UPSTREAM_FAILED:
                    all_gates.append(HardFailGate.GATE_INCOMPLETE_COVERAGE)
                    block_reasons.append(f"{spec.id}: SKIPPED_UPSTREAM_FAILED.")
                    continue

                ev_chunks = [c for c in self.chunks if c.chunk_id in set(cp.evidence_ids)]
                audit = _evaluate_stage3_audit(cp, spec, ev_chunks, reuse_llm_anchors=True)

                # If cross-chapter consistency failed after Stage 2, attempt bounded repair & re-audit.
                if (
                    mode in {"run", "resume"}
                    and audit.status == ChapterStatus.ACCEPTED_FAIL
                    and consistency_map.get(spec.id)
                    and cp.draft is not None
                ):
                    prior_repairs = sum(1 for a in cp.attempts if a.kind == "targeted_repair")
                    while (
                        audit.status == ChapterStatus.ACCEPTED_FAIL
                        and consistency_map.get(spec.id)
                        and cp.draft is not None
                        and prior_repairs < self.config.max_repair_retries
                    ):
                        prior_repairs += 1
                        failing_fields = _extract_audit_failing_fields(
                            cp.draft,
                            static_hashes.get(spec.id),
                        )
                        try:
                            repaired_raw = self.provider.repair_fields(
                                chapter_id=spec.id,
                                current_draft=cp.draft.model_dump(),
                                failing_fields=failing_fields,
                                errors=list(consistency_map.get(spec.id, [])),
                                evidence=ev_chunks,
                                attempt=prior_repairs,
                            )
                        except ProviderError as exc:
                            self.logger.log("CONSISTENCY_REPAIR_FAILED", chapter_id=spec.id, detail=str(exc))
                            break
                        repaired_draft, errs, _ = validate_draft_deterministic(
                            repaired_raw,
                            expected_chapter_id=spec.id,
                            evidence=ev_chunks,
                            static_hashes=static_hashes,
                        )
                        if repaired_draft is not None and cp.provisional:
                            repaired_draft = repaired_draft.model_copy(update={"provisional": True})
                        if repaired_draft is not None and spec.id in static_hashes and repaired_draft.static_sha256 is None:
                            repaired_draft = repaired_draft.model_copy(update={"static_sha256": static_hashes[spec.id]})
                        new_attempt = AttemptRecord(
                            attempt_number=len(cp.attempts) + 1,
                            kind="targeted_repair",
                            raw_output=repaired_raw,
                            errors=errs,
                            repaired_fields=failing_fields,
                        )
                        cp = cp.model_copy(
                            update={
                                "draft": repaired_draft if repaired_draft is not None else cp.draft,
                                "errors": errs,
                                "attempts": cp.attempts + [new_attempt],
                            }
                        )
                        drafts_for_consistency = {
                            cid: (cp.draft if cid == spec.id else c.draft)
                            for cid, c in checkpoints.items()
                            if (cp.draft if cid == spec.id else c.draft) is not None
                        }
                        try:
                            consistency_map = check_cross_chapter_consistency(
                                drafts_for_consistency,
                                provider=self.provider,
                            )
                        except ProviderError as exc:
                            consistency_audit_error = f"CONSISTENCY_UNAUDITED: {exc}"
                            self.logger.log("CONSISTENCY_AUDIT_FAILED", detail=str(exc))
                            consistency_map = check_cross_chapter_consistency(
                                drafts_for_consistency,
                                provider=None,
                            )
                        audit = _evaluate_stage3_audit(cp, spec, ev_chunks, reuse_llm_anchors=False)

                updated_status = audit.status
                cp = cp.model_copy(update={"audit": audit, "status": updated_status})
                checkpoints[spec.id] = cp
                self._save_chapter(cp)

                all_gates.extend(audit.hard_fail_gates)
                if audit.status != ChapterStatus.ACCEPTED_PASS:
                    block_reasons.append(f"{spec.id}: status={audit.status.value} findings={audit.findings}")
                if audit.rubric is not None and audit.rubric.total_score < 80.0:
                    block_reasons.append(f"{spec.id}: score {audit.rubric.total_score} < 80.0")

            # Compute diagnostic metrics across SCORED chapters only (never zero-fill NOT_SCORED)
            scored_totals = [
                cp.audit.rubric.total_score
                for cp in checkpoints.values()
                if cp.audit is not None and cp.audit.scored and cp.audit.rubric is not None
            ]
            diag_mean = round(sum(scored_totals) / len(scored_totals), 2) if scored_totals else None
            min_score = min(scored_totals) if scored_totals else None

            if len(checkpoints) < len(active_specs):
                all_gates.append(HardFailGate.GATE_INCOMPLETE_COVERAGE)
                block_reasons.append("Incomplete SOP: not all required chapters are present.")

            if diag_mean is not None and diag_mean < 85.0:
                block_reasons.append(f"SOP aggregate mean {diag_mean} < 85.0")

            if consistency_audit_error is not None:
                block_reasons.append(consistency_audit_error)

            all_gates = list(dict.fromkeys(all_gates))
            all_passed = (
                len(checkpoints) == len(active_specs)
                and not all_gates
                and consistency_audit_error is None
                and all(cp.status == ChapterStatus.ACCEPTED_PASS for cp in checkpoints.values())
                and min_score is not None
                and min_score >= 80.0
                and diag_mean is not None
                and diag_mean >= 85.0
            )

            published_path = self.run_dir / "published_sop.json"
            published_md_path = self.run_dir / "published_sop.md"
            published_tex_path = self.run_dir / "published_sop.tex"
            published_pdf_path = self.run_dir / "published_sop.pdf"
            if all_passed:
                overall = "PUBLISHABLE"
                effective_score = diag_mean or 0.0
                exit_code = 0
                write_json_atomic(
                    published_path,
                    {
                        "run_id": self.config.run_id,
                        "status": "READY_FOR_HUMAN_APPROVAL",
                        "human_approval_required": True,
                        "aggregate_score": effective_score,
                        "min_chapter_score": min_score,
                        "chapters": {
                            cid: cp.draft.model_dump(mode="json")
                            for cid, cp in checkpoints.items()
                            if cp.draft is not None
                        },
                    },
                )
                published_md_path.write_text(
                    _render_published_markdown(self.config.run_id, checkpoints, effective_score, min_score),
                    encoding="utf-8",
                )
                generate_playbook_latex_and_pdf(
                    run_dir=self.run_dir,
                    run_id=self.config.run_id,
                    chapters=checkpoints,
                    aggregate_score=effective_score,
                    min_chapter_score=min_score,
                    overall_status=overall,
                    provider=self.config.provider,
                    static_dir=self.config.static_dir,
                    kb_dir=self.config.knowledge_base_dir,
                    college_docs_dir=self.config.college_docs_dir,
                )
            else:
                overall = "BLOCKED"
                effective_score = 0.0
                exit_code = 3
                if published_path.exists():
                    published_path.unlink()
                if published_md_path.exists():
                    published_md_path.unlink()
                if published_tex_path.exists():
                    published_tex_path.unlink()
                if published_pdf_path.exists():
                    published_pdf_path.unlink()

            audit_report_payload = {
                "run_id": self.config.run_id,
                "overall_status": overall,
                "effective_publishable_score": effective_score,
                "diagnostic_only_mean": diag_mean,
                "min_chapter_score": min_score,
                "active_hard_fail_gates": [g.value for g in all_gates],
                "block_reasons": block_reasons,
                "consistency_conflicts": [msg for msgs in consistency_map.values() for msg in msgs],
                "chapters": {
                    cid: cp.audit.model_dump(mode="json") if cp.audit is not None else None
                    for cid, cp in sorted(checkpoints.items())
                },
            }
            write_json_atomic(self.run_dir / "audit_report.json", audit_report_payload)

            usage_summary = dict(self.provider.get_usage_summary())
            dense_idx = getattr(self.retriever, "dense_index", None)
            embedder = getattr(dense_idx, "embedder", None)
            if embedder is not None:
                usage_summary["embedding_calls"] = int(getattr(embedder, "embedding_calls", 0))
                usage_summary["embedding_tokens"] = int(getattr(embedder, "embedding_tokens", 0))

            manifest = RunManifest(
                run_id=self.config.run_id,
                provider=self.config.provider,
                model=self.provider.model,
                prompt_version=self.config.prompt_version,
                schema_version=self.config.schema_version,
                static_registry_hash=static_reg_hash,
                corpus_manifest_hash=corpus_hash,
                college_docs_hashes=self.college_docs_hashes,
                overall_status=overall,  # type: ignore[arg-type]
                effective_publishable_score=effective_score,
                diagnostic_only_mean=diag_mean,
                min_chapter_score=min_score,
                active_hard_fail_gates=all_gates,
                block_reasons=block_reasons,
                chapters=checkpoints,
                consistency_conflicts=[msg for msgs in consistency_map.values() for msg in msgs],
                usage_summary=usage_summary,
            )
            self._save_manifest(manifest)
            self.logger.log("USAGE_SUMMARY", **usage_summary)
            self.logger.log("PUBLICATION_GATE", overall_status=overall, exit_code=exit_code)
            return manifest, exit_code

        # Pure 'generate' mode saves manifest IN_PROGRESS
        usage_summary = dict(self.provider.get_usage_summary())
        manifest = RunManifest(
            run_id=self.config.run_id,
            provider=self.config.provider,
            model=self.provider.model,
            prompt_version=self.config.prompt_version,
            schema_version=self.config.schema_version,
            static_registry_hash=static_reg_hash,
            corpus_manifest_hash=corpus_hash,
            college_docs_hashes=self.college_docs_hashes,
            overall_status="IN_PROGRESS",
            chapters=checkpoints,
            usage_summary=usage_summary,
        )
        self._save_manifest(manifest)
        return manifest, 0
