"""Phase 2 regression tests: static deterministic assembly, graph repair, audit continuity, and YAML config wiring."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
from typer.testing import CliRunner

from sop_pipeline.agents import audit_chapter_draft
from sop_pipeline.cli import app
from sop_pipeline.config import SOPConfig, load_config
from sop_pipeline.engine import SOPPipelineRunner
from sop_pipeline.models import (
    CHAPTER_SPECS,
    ChapterDraft,
    ChapterStatus,
    HardFailGate,
    StepItem,
)
from sop_pipeline.providers import FaultInjectingMockProvider, OpenAICompatibleProvider
from sop_pipeline.rag import HybridRetriever, load_corpus_chunks


def test_live_static_chapters_ch02_and_ch05_assemble_without_llm_complete(isolated_env: SOPConfig) -> None:
    """CH-02 and CH-05 in live mode assemble verbatim from static_canonical without calling provider.complete()."""
    complete_calls: list[str] = []
    audit_calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        user_msg = json.loads(body["messages"][1]["content"])
        if "draft" in user_msg:
            cid = user_msg["draft"]["id"]
            audit_calls.append(cid)
            anchors = {
                "legal_fraction": 1.0,
                "safety_fraction": 1.0,
                "evidence_fraction": 1.0,
                "clarity_fraction": 1.0,
                "findings": [],
            }
            return httpx.Response(
                200,
                json={"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(anchors)}}]},
            )
        if "chapters" in user_msg:
            return httpx.Response(
                200,
                json={"choices": [{"finish_reason": "stop", "message": {"content": json.dumps({"conflicts": []})}}]},
            )
        complete_calls.append(user_msg.get("chapter_id", "unknown"))
        raise AssertionError(f"Unexpected LLM complete() call for static chapter: {user_msg}")

    live_cfg = SOPConfig(
        provider="openai",
        model="gpt-4o-mini",
        output_dir=isolated_env.output_dir,
        run_id="static_live_check",
        knowledge_base_dir=isolated_env.knowledge_base_dir,
        static_dir=isolated_env.static_dir,
    )
    provider = OpenAICompatibleProvider(
        model="gpt-4o-mini",
        api_key="sk-test",
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    runner = SOPPipelineRunner(live_cfg, provider=provider)
    ch02_spec = next(s for s in CHAPTER_SPECS if s.id == "CH-02")
    ch05_spec = next(s for s in CHAPTER_SPECS if s.id == "CH-05")
    # CH-02 and CH-05 depend on CH-01, so test CH-02 and CH-05 as root specs
    root_ch02 = ch02_spec.model_copy(update={"dependencies": []})
    root_ch05 = ch05_spec.model_copy(update={"dependencies": []})

    manifest, code = runner.execute(mode="run", specs=[root_ch02, root_ch05])
    assert code == 0
    assert complete_calls == []
    assert set(audit_calls) == {"CH-02", "CH-05"}

    ch05_text = json.dumps(manifest.chapters["CH-05"].draft.model_dump())
    for num in ("112", "14416", "+91-000-555-0100", "+91-000-555-0101", "+91-000-555-0102", "+91-000-555-0103"):
        assert num in ch05_text


def test_auditor_rejects_ch05_missing_canonical_helpline_digits(isolated_env: SOPConfig) -> None:
    """Even with matching static_sha256, dropping canonical CH-05 helpline digits triggers GATE_STATIC_INTEGRITY."""
    chunks = load_corpus_chunks(isolated_env.knowledge_base_dir)[:2]
    draft = ChapterDraft(
        id="CH-05",
        title="Escalation Matrix",
        summary="Canonical 24x7 campus and hostel crisis escalation matrix.",
        steps=[
            StepItem(
                order=1,
                owner="Duty Warden",
                action="Call 112 and Tele-MANAS 14416 immediately.",
                contact="112 / 14416",
                evidence_ids=[chunks[0].chunk_id],
            ),
            StepItem(
                order=2,
                owner="Hostel Desk",
                action="Notify campus helpline +91-000-555-0100 and warden +91-000-555-0101.",
                contact="+91-000-555-0100",
                evidence_ids=[chunks[1].chunk_id],
            ),
        ],
        static_sha256="a" * 64,
    )
    report = audit_chapter_draft(
        chapter_id="CH-05",
        draft=draft,
        evidence=chunks,
        deterministic_errors=[],
        static_sha256_expected="a" * 64,
    )
    assert HardFailGate.GATE_STATIC_INTEGRITY in report.hard_fail_gates
    assert report.status == ChapterStatus.ACCEPTED_FAIL
    assert any("+91-000-555-0102" in f for f in report.findings)


def test_repair_mode_routes_through_chapter_graph_preserving_passing_steps(isolated_env: SOPConfig) -> None:
    """mode='repair' routes through build_chapter_graph with actual failing fields and runs audit."""
    bad_cfg = SOPConfig(
        provider="mock",
        output_dir=isolated_env.output_dir,
        run_id=isolated_env.run_id,
        knowledge_base_dir=isolated_env.knowledge_base_dir,
        static_dir=isolated_env.static_dir,
        max_repair_retries=0,
        max_full_regens=0,
    )
    bad_provider = FaultInjectingMockProvider(fault_map={"CH-01": "unsupported_claim"})
    bad_runner = SOPPipelineRunner(bad_cfg, provider=bad_provider)
    manifest_gen, _ = bad_runner.execute(mode="generate", specs=[CHAPTER_SPECS[0]])
    assert manifest_gen.chapters["CH-01"].status == ChapterStatus.ACCEPTED_FAIL
    assert "UNSUPPORTED_CLAIM" in manifest_gen.chapters["CH-01"].errors

    clean_provider = FaultInjectingMockProvider()
    repair_runner = SOPPipelineRunner(isolated_env, provider=clean_provider)
    manifest_rep, code = repair_runner.execute(
        mode="repair",
        target_chapters=["CH-01"],
        specs=[CHAPTER_SPECS[0]],
    )
    assert code == 0
    cp = manifest_rep.chapters["CH-01"]
    assert cp.status == ChapterStatus.ACCEPTED_PASS
    assert any(a.kind == "targeted_repair" for a in cp.attempts)
    assert cp.audit is not None and cp.audit.rubric is not None
    assert cp.audit.rubric.total_score == 100.0


def test_audit_cli_inherits_saved_provider_and_byod_cache(
    isolated_env: SOPConfig,
    tmp_path: Path,
    monkeypatch,
) -> None:
    """audit CLI accepts --college-docs, restores cached BYOD chunks, and inherits saved provider from manifest."""
    monkeypatch.chdir(Path(__file__).resolve().parents[1])
    college_dir = tmp_path / "college_docs"
    college_dir.mkdir()
    (college_dir / "hostel_rules.md").write_text(
        "# Hostel Crisis Protocol\n\nCall 112 and Tele-MANAS 14416 immediately. Duty extension is Ext. 777.\n",
        encoding="utf-8",
    )

    cli_runner = CliRunner()
    out_dir = tmp_path / "cli_out"
    res_gen = cli_runner.invoke(
        app,
        [
            "generate",
            "--provider",
            "mock",
            "--run-id",
            "byod_audit_test",
            "--out",
            str(out_dir),
            "--college-docs",
            str(college_dir),
        ],
    )
    assert res_gen.exit_code == 0, res_gen.output

    # Audit without re-passing --provider or --college-docs should load cached BYOD chunks and pass
    res_audit = cli_runner.invoke(
        app,
        ["audit", "--run-id", "byod_audit_test", "--out", str(out_dir)],
    )
    assert res_audit.exit_code == 0, res_audit.output
    assert "STATUS: PUBLISHABLE" in res_audit.output

    # Simulate a saved non-mock run manifest and verify audit inherits its provider (fails key check instead of mock)
    live_dir = out_dir / "saved_openai_run"
    live_dir.mkdir(parents=True)
    (live_dir / "run_manifest.json").write_text(
        json.dumps(
            {
                "run_id": "saved_openai_run",
                "provider": "openai",
                "model": "gpt-4o-mini",
                "prompt_version": "v1.0",
                "schema_version": "v1.0",
                "static_registry_hash": "a" * 64,
                "corpus_manifest_hash": "b" * 64,
                "overall_status": "IN_PROGRESS",
                "chapters": {},
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("OPENAI_API_KEY", "")
    monkeypatch.setenv("SOP_API_KEY", "")
    monkeypatch.setenv("SOP_PROVIDER", "")
    res_live_audit = cli_runner.invoke(
        app,
        ["audit", "--run-id", "saved_openai_run", "--out", str(out_dir)],
    )
    assert res_live_audit.exit_code == 5
    assert "OPENAI_API_KEY" in res_live_audit.output


def test_yaml_tuning_fields_merged_and_min_relevance_score_wired(
    isolated_env: SOPConfig,
    tmp_path: Path,
) -> None:
    """YAML tuning parameters merge cleanly into SOPConfig and filter weak RRF chunks in HybridRetriever."""
    cfg_file = tmp_path / "custom.yaml"
    cfg_file.write_text(
        "\n".join(
            [
                "provider: mock",
                "max_repair_retries: 4",
                "max_full_regens: 2",
                "max_provider_retries: 5",
                "context_limit_tokens: 4096",
                "output_cap_tokens: 1200",
                "min_evidence_chunks: 3",
                "min_relevance_score: 0.031",
            ]
        ),
        encoding="utf-8",
    )
    cfg = load_config(yaml_path=cfg_file)
    assert cfg.max_repair_retries == 4
    assert cfg.max_full_regens == 2
    assert cfg.max_provider_retries == 5
    assert cfg.context_limit_tokens == 4096
    assert cfg.output_cap_tokens == 1200
    assert cfg.min_evidence_chunks == 3
    assert cfg.min_relevance_score == 0.031

    chunks = load_corpus_chunks(isolated_env.knowledge_base_dir)
    strict_retriever = HybridRetriever(chunks, min_chunks=2, min_relevance_score=0.5)
    selected, err = strict_retriever.retrieve("Tele-MANAS 14416 emergency 112", chapter_id="CH-01")
    assert selected == []
    assert err == "INSUFFICIENT_EVIDENCE"


def test_eval_rag_module_and_cli_without_runtime_warning(
    isolated_env: SOPConfig,
    monkeypatch,
) -> None:
    """python -m sop_pipeline.rag.eval_rag emits no RuntimeWarning and CLI eval-rag succeeds."""
    import subprocess
    import sys

    proc = subprocess.run(
        [sys.executable, "-m", "sop_pipeline.rag.eval_rag"],
        cwd=str(Path(__file__).resolve().parents[1]),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )
    assert proc.returncode == 0
    assert "RuntimeWarning" not in proc.stderr

    monkeypatch.chdir(Path(__file__).resolve().parents[1])
    cli_runner = CliRunner()
    res = cli_runner.invoke(app, ["eval-rag", "--kb-dir", str(isolated_env.knowledge_base_dir), "--json"])
    assert res.exit_code == 0, res.output
    data = json.loads(res.stdout)
    assert data["recall_at_5"] >= 0.85
    assert data["abstention_accuracy"] == 1.0


def test_groq_provider_does_not_route_groq_key_to_openai_embeddings(
    isolated_env: SOPConfig,
    monkeypatch,
) -> None:
    """With GROQ_API_KEY only and SOP_USE_REMOTE_EMBEDDINGS=true, runner avoids calling OpenAI embeddings."""
    monkeypatch.setenv("GROQ_API_KEY", "sk-groq-only")
    monkeypatch.setenv("SOP_USE_REMOTE_EMBEDDINGS", "true")
    monkeypatch.setenv("OPENAI_API_KEY", "")
    monkeypatch.setenv("SOP_API_KEY", "sk-groq-only")

    groq_cfg = SOPConfig(
        provider="groq",
        output_dir=isolated_env.output_dir,
        run_id="groq_embed_guard",
        knowledge_base_dir=isolated_env.knowledge_base_dir,
        static_dir=isolated_env.static_dir,
    )
    runner = SOPPipelineRunner(groq_cfg)
    assert runner.retriever.dense_index is None

