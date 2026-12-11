"""LangGraph chapter orchestration, DAG continuation, checkpointing, and publication gate."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from sop_pipeline.agents import audit_chapter_draft, check_cross_chapter_consistency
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
    ProviderTimeoutError,
    ProviderTruncationError,
)
from sop_pipeline.rag import ChromaDenseIndex, HybridRetriever, OpenAIEmbeddingClient, load_corpus_chunks
from sop_pipeline.utils import (
    EventLogger,
    compute_input_fingerprint,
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
    evidence: list[EvidenceChunk]
    raw_output: str
    draft: ChapterDraft | None
    errors: list[str]
    failing_fields: list[str]
    attempts: list[AttemptRecord]
    repair_count: int
    regen_count: int
    provider_retries: int
    timed_out: bool
    status: ChapterStatus


def make_provider(config: SOPConfig) -> BaseLLMProvider:
    """Instantiate configured LLM provider."""
    if config.provider == "mock":
        return FaultInjectingMockProvider(fault_scenario=config.fault_scenario)
    if config.provider == "openai":
        return OpenAICompatibleProvider(model=config.model, base_url=config.base_url)
    raise ValueError(f"Unsupported provider: {config.provider}")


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
                "attempts": [],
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
                    attempt=prov_tries,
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
        current_dict: dict[str, Any] | None = None
        if state.get("draft") is not None:
            current_dict = state["draft"].model_dump()
        elif state.get("raw_output"):
            try:
                parsed = json.loads(state["raw_output"])
                if isinstance(parsed, dict):
                    current_dict = parsed
            except Exception:
                current_dict = None

        if repair_count < config.max_repair_retries and current_dict is not None:
            # Hash passing steps so targeted repair never silently mutates passing fields
            passing_hashes = {
                i: sha256_json(step)
                for i, step in enumerate(current_dict.get("steps", []))
                if not any(f.startswith(f"steps[{i}]") for f in state.get("failing_fields", []))
            }
            try:
                repaired_raw = provider.repair_fields(
                    chapter_id=cid,
                    current_draft=current_dict,
                    failing_fields=state.get("failing_fields", []),
                    errors=state.get("errors", []),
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

    def route_after_retrieve(state: ChapterGraphState) -> str:
        return "finish" if state.get("errors") else "generate"

    def route_after_validate(state: ChapterGraphState) -> str:
        if state.get("timed_out") or not state.get("errors"):
            return "finish"
        can_parse_json = state.get("draft") is not None or state.get("raw_output", "").lstrip().startswith("{")
        if state.get("repair_count", 0) < config.max_repair_retries and can_parse_json:
            return "repair"
        if state.get("regen_count", 0) < config.max_full_regens:
            return "full_regen"
        return "finish"

    def route_after_repair(state: ChapterGraphState) -> str:
        if state.get("timed_out"):
            return "finish"
        return "validate"

    def finish_node(state: ChapterGraphState) -> dict[str, Any]:
        if state.get("timed_out") or "INSUFFICIENT_EVIDENCE" in state.get("errors", []) or "SOURCE_CONFLICT" in state.get("errors", []):
            return {"status": ChapterStatus.NOT_GENERATED}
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
    graph.add_node("finish", finish_node)

    graph.add_edge(START, "retrieve")
    graph.add_conditional_edges("retrieve", route_after_retrieve, {"finish": "finish", "generate": "generate"})
    graph.add_edge("generate", "validate")
    graph.add_conditional_edges(
        "validate",
        route_after_validate,
        {"finish": "finish", "repair": "repair", "full_regen": "generate"},
    )
    graph.add_conditional_edges("repair", route_after_repair, {"finish": "finish", "validate": "validate"})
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
        self.chunks = chunks if chunks is not None else load_corpus_chunks(config.knowledge_base_dir)
        resolved_dense = dense_index
        if (
            resolved_dense is None
            and config.provider == "openai"
            and (os.getenv("OPENAI_API_KEY") or os.getenv("SOP_API_KEY"))
        ):
            embedder = OpenAIEmbeddingClient(model=config.embedding_model, base_url=config.base_url)
            resolved_dense = ChromaDenseIndex(config.knowledge_base_dir / ".chroma", embedder)
        self.retriever = HybridRetriever(
            self.chunks,
            min_chunks=config.min_evidence_chunks,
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
                    checkpoints[dep].status in {ChapterStatus.ACCEPTED_FAIL, ChapterStatus.PROVISIONAL}
                    for dep in spec.dependencies
                    if dep in checkpoints
                )

                # Repair existing failed draft if in repair mode
                if mode == "repair" and prev is not None and prev.draft is not None:
                    chunks, _ = self.retriever.retrieve(spec.query, chapter_id=spec.id, top_k=5)
                    repaired_raw = self.provider.repair_fields(
                        chapter_id=spec.id,
                        current_draft=prev.draft.model_dump(),
                        failing_fields=["steps[0]"],
                        errors=prev.errors,
                        evidence=chunks,
                        attempt=1,
                    )
                    draft, errs, _ = validate_draft_deterministic(
                        repaired_raw,
                        expected_chapter_id=spec.id,
                        evidence=chunks,
                        static_hashes=static_hashes,
                    )
                    status = ChapterStatus.ACCEPTED_PASS if not errs else ChapterStatus.ACCEPTED_FAIL
                    cp = ChapterCheckpoint(
                        chapter_id=spec.id,
                        input_fingerprint=fp,
                        status=status,
                        draft=draft,
                        evidence_ids=[c.chunk_id for c in chunks],
                        attempts=prev.attempts
                        + [
                            AttemptRecord(
                                attempt_number=len(prev.attempts) + 1,
                                kind="targeted_repair",
                                raw_output=repaired_raw,
                                errors=errs,
                            )
                        ],
                        errors=errs,
                        provisional=provisional,
                    )
                    checkpoints[spec.id] = cp
                    self._save_chapter(cp)
                    self.logger.log("CHAPTER_REPAIRED", chapter_id=spec.id, status=status.value)
                    continue

                upstream_ctx = {
                    dep: checkpoints[dep].draft.summary
                    for dep in spec.dependencies
                    if dep in checkpoints and checkpoints[dep].draft is not None
                }
                result = graph.invoke(
                    {
                        "chapter_id": spec.id,
                        "title": spec.title,
                        "query": spec.query,
                        "static_payload": static_payloads.get(spec.id),
                        "upstream_context": upstream_ctx,
                        "provisional": provisional,
                    }
                )
                ev_list = result.get("evidence", [])
                initial_audit = (
                    audit_chapter_draft(
                        chapter_id=spec.id,
                        draft=result.get("draft"),
                        evidence=ev_list,
                        deterministic_errors=result.get("errors", []),
                        static_sha256_expected=static_hashes.get(spec.id),
                    )
                    if mode in {"run", "resume", "repair"}
                    else None
                )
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

        if mode in {"run", "audit", "resume", "repair"}:
            drafts_for_consistency = {
                cid: cp.draft for cid, cp in checkpoints.items() if cp.draft is not None
            }
            consistency_map = check_cross_chapter_consistency(
                drafts_for_consistency,
                provider=self.provider,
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
                llm_anchors = (
                    self.provider.audit_chapter(
                        spec.id,
                        cp.draft.model_dump(mode="json"),
                        ev_chunks,
                    )
                    if cp.draft is not None
                    else None
                )
                audit = audit_chapter_draft(
                    chapter_id=spec.id,
                    draft=cp.draft,
                    evidence=ev_chunks,
                    deterministic_errors=cp.errors,
                    static_sha256_expected=static_hashes.get(spec.id),
                    consistency_conflicts=consistency_map.get(spec.id),
                    llm_anchors=llm_anchors,
                )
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

            all_gates = list(dict.fromkeys(all_gates))
            all_passed = (
                len(checkpoints) == len(active_specs)
                and not all_gates
                and all(cp.status == ChapterStatus.ACCEPTED_PASS for cp in checkpoints.values())
                and min_score is not None
                and min_score >= 80.0
                and diag_mean is not None
                and diag_mean >= 85.0
            )

            published_path = self.run_dir / "published_sop.json"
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
            else:
                overall = "BLOCKED"
                effective_score = 0.0
                exit_code = 3
                if published_path.exists():
                    published_path.unlink()

            manifest = RunManifest(
                run_id=self.config.run_id,
                provider=self.config.provider,
                model=self.provider.model,
                prompt_version=self.config.prompt_version,
                schema_version=self.config.schema_version,
                static_registry_hash=static_reg_hash,
                corpus_manifest_hash=corpus_hash,
                overall_status=overall,  # type: ignore[arg-type]
                effective_publishable_score=effective_score,
                diagnostic_only_mean=diag_mean,
                min_chapter_score=min_score,
                active_hard_fail_gates=all_gates,
                block_reasons=block_reasons,
                chapters=checkpoints,
                consistency_conflicts=[msg for msgs in consistency_map.values() for msg in msgs],
            )
            self._save_manifest(manifest)
            self.logger.log("PUBLICATION_GATE", overall_status=overall, exit_code=exit_code)
            return manifest, exit_code

        # Pure 'generate' mode saves manifest IN_PROGRESS
        manifest = RunManifest(
            run_id=self.config.run_id,
            provider=self.config.provider,
            model=self.provider.model,
            prompt_version=self.config.prompt_version,
            schema_version=self.config.schema_version,
            static_registry_hash=static_reg_hash,
            corpus_manifest_hash=corpus_hash,
            overall_status="IN_PROGRESS",
            chapters=checkpoints,
        )
        self._save_manifest(manifest)
        return manifest, 0
