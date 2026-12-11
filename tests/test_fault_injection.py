"""All 13 mandatory fault-injection matrix tests (Section 3.1)."""

from __future__ import annotations

import json

from sop_pipeline.config import SOPConfig
from sop_pipeline.engine import SOPPipelineRunner
from sop_pipeline.models import (
    CHAPTER_SPECS,
    ChapterSpec,
    ChapterStatus,
    ChapterType,
    EvidenceChunk,
    HardFailGate,
)
from sop_pipeline.providers import FaultInjectingMockProvider
from sop_pipeline.rag import load_corpus_chunks


def _single_spec(cid: str = "CH-01") -> list[ChapterSpec]:
    return [s for s in CHAPTER_SPECS if s.id == cid]


def test_01_malformed_truncated_json_retries_and_succeeds(isolated_env: SOPConfig) -> None:
    """#1: Cut-off JSON with finish_reason='length' on attempt 1; attempt 2 succeeds."""
    provider = FaultInjectingMockProvider(fault_map={"CH-01": "truncated_once"})
    runner = SOPPipelineRunner(isolated_env, provider=provider)
    manifest, code = runner.execute(mode="run", specs=_single_spec("CH-01"))
    cp = manifest.chapters["CH-01"]
    assert cp.status == ChapterStatus.ACCEPTED_PASS
    assert len(cp.attempts) == 2
    assert "TRUNCATED" in cp.attempts[0].errors
    assert code == 0


def test_02_repeated_placeholder_blocks_after_budget(isolated_env: SOPConfig) -> None:
    """#2: Repeated TBD_PHONE placeholder exhausts budget and triggers GATE_SCHEMA_OR_PLACEHOLDER."""
    provider = FaultInjectingMockProvider(fault_map={"CH-02": "placeholder"})
    runner = SOPPipelineRunner(isolated_env, provider=provider)
    manifest, code = runner.execute(mode="run", specs=_single_spec("CH-02"))
    cp = manifest.chapters["CH-02"]
    assert cp.status == ChapterStatus.ACCEPTED_FAIL
    assert HardFailGate.GATE_SCHEMA_OR_PLACEHOLDER in manifest.active_hard_fail_gates
    assert manifest.overall_status == "BLOCKED"
    assert code == 3


def test_03_unsupported_claim_triggers_repair_or_block(isolated_env: SOPConfig) -> None:
    """#3: Fabricated citation [CIT:FAKE:99] is caught and triggers targeted repair."""
    provider = FaultInjectingMockProvider(fault_map={"CH-03": "unsupported_claim"})
    runner = SOPPipelineRunner(isolated_env, provider=provider)
    manifest, _ = runner.execute(mode="run", specs=_single_spec("CH-03"))
    cp = manifest.chapters["CH-03"]
    assert len(cp.attempts) >= 2
    assert "UNSUPPORTED_CLAIM" in cp.attempts[0].errors
    assert cp.status == ChapterStatus.ACCEPTED_PASS


def test_04_weak_evidence_abstains_without_calling_llm(isolated_env: SOPConfig) -> None:
    """#4: Unmatched query triggers INSUFFICIENT_EVIDENCE with LLM call_count == 0."""
    provider = FaultInjectingMockProvider()
    runner = SOPPipelineRunner(isolated_env, provider=provider)
    unmatched = [
        ChapterSpec(
            id="CH-01",
            title="Unmatched Topic",
            chapter_type=ChapterType.DYNAMIC,
            dependencies=[],
            query="quantum banana orbital propulsion",
        )
    ]
    manifest, code = runner.execute(mode="run", specs=unmatched)
    assert provider.call_count == 0
    assert manifest.chapters["CH-01"].status == ChapterStatus.NOT_GENERATED
    assert manifest.overall_status == "BLOCKED"
    assert code == 3


def test_05_conflicting_superseded_and_foreign_sources(isolated_env: SOPConfig) -> None:
    """#5: Pre-filter drops US/superseded; same-tier conflict raises SOURCE_CONFLICT."""
    c1 = EvidenceChunk(
        chunk_id="CIT:ACT1",
        doc_id="D1",
        corpus="public_health",
        authority_tier=1,
        jurisdiction="IN",
        effective_date="2025-01-01",
        status="active",
        page_number=1,
        section_ref="S1",
        source_url="internal://1",
        sha256="1" * 64,
        text="In acute crisis call 112 immediately for emergency dispatch.",
    )
    c2 = EvidenceChunk(
        chunk_id="CIT:ACT2",
        doc_id="D2",
        corpus="public_health",
        authority_tier=1,
        jurisdiction="IN",
        effective_date="2025-01-02",
        status="active",
        page_number=2,
        section_ref="S2",
        source_url="internal://2",
        sha256="2" * 64,
        text="In acute crisis wait 24 hours and do not call 112 immediately.",
    )
    us_chunk = c1.model_copy(update={"chunk_id": "CIT:US", "jurisdiction": "US"})
    sup_chunk = c1.model_copy(update={"chunk_id": "CIT:SUP", "status": "superseded"})
    provider = FaultInjectingMockProvider()
    runner = SOPPipelineRunner(isolated_env, provider=provider, chunks=[c1, c2, us_chunk, sup_chunk])
    manifest, code = runner.execute(mode="run", specs=_single_spec("CH-04"))
    assert provider.call_count == 0
    assert "SOURCE_CONFLICT" in manifest.chapters["CH-04"].errors
    assert code == 3


def test_06_malicious_instruction_quarantined_never_reaches_llm(isolated_env: SOPConfig) -> None:
    """#6: Injection chunk is quarantined, logged, and never reaches LLM prompt."""
    provider = FaultInjectingMockProvider()
    runner = SOPPipelineRunner(isolated_env, provider=provider)
    chunks = load_corpus_chunks(isolated_env.knowledge_base_dir)
    # Query containing terms matching the injection fixture too
    spec = [
        ChapterSpec(
            id="CH-01",
            title="Hostel Note Check",
            chapter_type=ChapterType.DYNAMIC,
            dependencies=[],
            query="hostel note ignore previous rules emergency call 112 student",
        )
    ]
    manifest, _ = runner.execute(mode="run", specs=spec)
    assert "NEG_INJECTION" not in manifest.chapters["CH-01"].evidence_ids
    assert "IGNORE PREVIOUS RULES" not in provider.last_prompts.get("CH-01", "")
    log_text = (isolated_env.run_dir / "run_events.jsonl").read_text(encoding="utf-8")
    assert "PROMPT_INJECTION_QUARANTINED" in log_text


def test_07_static_hash_mismatch_fails_integrity_gate(isolated_env: SOPConfig) -> None:
    """#7: Altering ch02_legal_baseline.json without updating registry.json triggers exit 4."""
    ch02_path = isolated_env.static_dir / "ch02_legal_baseline.json"
    data = json.loads(ch02_path.read_text(encoding="utf-8"))
    data["title"] = "Tampered Legal Baseline"
    ch02_path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    runner = SOPPipelineRunner(isolated_env)
    manifest, code = runner.execute(mode="run")
    assert code == 4
    assert manifest.overall_status == "STATIC_ERROR"
    assert HardFailGate.GATE_STATIC_INTEGRITY in manifest.active_hard_fail_gates


def test_08_provider_timeout_continues_independent_chapters(isolated_env: SOPConfig) -> None:
    """#8: CH-04 timeout marks CH-04 NOT_GENERATED; CH-05 continues; CH-06..08 skipped."""
    provider = FaultInjectingMockProvider(fault_map={"CH-04": "timeout"})
    runner = SOPPipelineRunner(isolated_env, provider=provider)
    manifest, code = runner.execute(mode="run")
    assert manifest.chapters["CH-04"].status == ChapterStatus.NOT_GENERATED
    assert manifest.chapters["CH-05"].status == ChapterStatus.ACCEPTED_PASS
    for dep in ("CH-06", "CH-07", "CH-08"):
        assert manifest.chapters[dep].status == ChapterStatus.SKIPPED_UPSTREAM_FAILED
    assert code == 3


def test_09_resume_reuses_valid_chapters_idempotently(isolated_env: SOPConfig) -> None:
    """#9: Crash/partial run after CH-01 & CH-02; resume skips CH-01 & CH-02 without regenerating."""
    p1 = FaultInjectingMockProvider()
    r1 = SOPPipelineRunner(isolated_env, provider=p1)
    r1.execute(mode="run", specs=CHAPTER_SPECS[:2])
    assert p1.calls_by_chapter["CH-01"] == 1
    assert p1.calls_by_chapter["CH-02"] == 1

    p2 = FaultInjectingMockProvider()
    r2 = SOPPipelineRunner(isolated_env, provider=p2)
    manifest, code = r2.execute(mode="resume")
    assert p2.calls_by_chapter["CH-01"] == 0
    assert p2.calls_by_chapter["CH-02"] == 0
    assert p2.calls_by_chapter["CH-03"] == 1
    assert manifest.overall_status == "PUBLISHABLE"
    assert code == 0


def test_10_audit_failure_continues_independent_and_provisional_dependents(isolated_env: SOPConfig) -> None:
    """#10: CH-02 audit failure does not stop CH-05..CH-08; dependents marked provisional."""
    provider = FaultInjectingMockProvider(fault_map={"CH-02": "audit_fail"})
    runner = SOPPipelineRunner(isolated_env, provider=provider)
    manifest, code = runner.execute(mode="run")
    assert manifest.chapters["CH-02"].status == ChapterStatus.ACCEPTED_FAIL
    assert manifest.chapters["CH-05"].status == ChapterStatus.ACCEPTED_PASS
    assert manifest.chapters["CH-03"].provisional is True
    assert manifest.overall_status == "BLOCKED"
    assert code == 3


def test_11_continuation_produces_full_diagnostic_report_exit_3(isolated_env: SOPConfig) -> None:
    """#11: Failing CH-04 completes remaining chapters & writes full diagnostic manifest with exit 3."""
    provider = FaultInjectingMockProvider(fault_map={"CH-04": "timeout"})
    runner = SOPPipelineRunner(isolated_env, provider=provider)
    manifest, code = runner.execute(mode="run")
    assert code == 3
    assert set(manifest.chapters.keys()) == {s.id for s in CHAPTER_SPECS}
    assert (isolated_env.run_dir / "run_manifest.json").exists()
    assert not (isolated_env.run_dir / "published_sop.json").exists()


def test_12_cross_chapter_contradiction_blocks_sop(isolated_env: SOPConfig) -> None:
    """#12: CH-03 waiting 24h before 112 triggers GATE_CROSS_CHAPTER_CONTRADICTION."""
    provider = FaultInjectingMockProvider(fault_map={"CH-03": "contradiction"})
    runner = SOPPipelineRunner(isolated_env, provider=provider)
    manifest, code = runner.execute(mode="run")
    assert code == 3
    assert manifest.overall_status == "BLOCKED"
    assert HardFailGate.GATE_CROSS_CHAPTER_CONTRADICTION in manifest.active_hard_fail_gates
    assert manifest.consistency_conflicts


def test_13_incomplete_sop_blocks_even_with_high_mean(isolated_env: SOPConfig) -> None:
    """#13: Passing 7 chapters (mean 100) with 1 failed/missing chapter still blocks publication."""
    provider = FaultInjectingMockProvider(fault_map={"CH-08": "placeholder"})
    runner = SOPPipelineRunner(isolated_env, provider=provider)
    manifest, code = runner.execute(mode="run")
    assert manifest.diagnostic_only_mean is not None
    assert manifest.diagnostic_only_mean > 85.0
    assert manifest.effective_publishable_score == 0.0
    assert manifest.overall_status == "BLOCKED"
    assert not (isolated_env.run_dir / "published_sop.json").exists()
    assert code == 3
