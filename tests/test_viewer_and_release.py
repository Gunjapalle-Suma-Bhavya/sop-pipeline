"""Tests for read-only Streamlit viewer helpers and release secret/PII hygiene."""

from __future__ import annotations

import re
from pathlib import Path

from sop_pipeline.config import SOPConfig
from sop_pipeline.engine import SOPPipelineRunner
from sop_pipeline.providers import FaultInjectingMockProvider
from sop_pipeline.viewer import build_scorecard_rows, list_run_ids, load_run_manifest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SECRET_PATTERNS = [
    re.compile(r"sk-[A-Za-z0-9]{20,}"),
    re.compile(r"gsk_[A-Za-z0-9]{20,}"),
    re.compile(r"AIza[0-9A-Za-z\-_]{30,}"),
]


def test_viewer_helpers_handle_publishable_and_blocked_not_scored(isolated_env: SOPConfig) -> None:
    # 1. Clean publishable run
    SOPPipelineRunner(isolated_env).execute(mode="run")
    # 2. Blocked run with CH-04 timeout and CH-06..08 skipped
    blocked_cfg = SOPConfig(
        provider="mock",
        output_dir=isolated_env.output_dir,
        run_id="blocked_run",
        knowledge_base_dir=isolated_env.knowledge_base_dir,
        static_dir=isolated_env.static_dir,
        fault_scenario="timeout_ch04",
    )
    SOPPipelineRunner(
        blocked_cfg,
        provider=FaultInjectingMockProvider(fault_scenario="timeout_ch04"),
    ).execute(mode="run")

    runs = list_run_ids(isolated_env.output_dir)
    assert runs == ["blocked_run", "test_run"]

    ok_manifest = load_run_manifest(isolated_env.output_dir, "test_run")
    ok_rows = build_scorecard_rows(ok_manifest)
    assert len(ok_rows) == 8
    assert all(r["total_score"] == 100.0 for r in ok_rows)

    blocked_manifest = load_run_manifest(isolated_env.output_dir, "blocked_run")
    blocked_rows = {r["chapter_id"]: r for r in build_scorecard_rows(blocked_manifest)}
    assert blocked_rows["CH-04"]["total_score"] == "NOT_SCORED"
    assert blocked_rows["CH-06"]["total_score"] == "NOT_SCORED"
    assert blocked_rows["CH-05"]["total_score"] == 100.0


def test_no_api_keys_in_repo_or_ai_interaction_log() -> None:
    """Verify zero API keys or secret tokens exist in source, docs, or ai_interaction_log."""
    for folder in ("src", "docs", "tests", "ai_interaction_log", "static_canonical", "knowledge_base"):
        base = PROJECT_ROOT / folder
        for fpath in base.rglob("*"):
            if not fpath.is_file() or ".chroma" in fpath.parts:
                continue
            text = fpath.read_text(encoding="utf-8", errors="ignore")
            for pat in SECRET_PATTERNS:
                assert not pat.search(text), f"Potential secret pattern found in {fpath}"
