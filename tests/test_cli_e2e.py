"""End-to-end Typer CLI tests covering run, generate, audit, resume, repair, and exit codes."""

from __future__ import annotations

import shutil
from pathlib import Path

from typer.testing import CliRunner

from sop_pipeline.cli import app

runner = CliRunner()
PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_cli_full_mock_run_generate_audit_resume_and_repair(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(PROJECT_ROOT)
    out_dir = tmp_path / "outputs"

    # 1. Full happy-path run -> exit 0, published_sop.json created
    res_run = runner.invoke(app, ["run", "--provider", "mock", "--run-id", "e2e_ok", "--out", str(out_dir)])
    assert res_run.exit_code == 0, res_run.output
    assert "STATUS: PUBLISHABLE" in res_run.output
    assert (out_dir / "e2e_ok" / "published_sop.json").exists()

    # 2. Separate generate then audit -> exit 0
    res_gen = runner.invoke(app, ["generate", "--provider", "mock", "--run-id", "e2e_gen", "--out", str(out_dir)])
    assert res_gen.exit_code == 0, res_gen.output
    res_aud = runner.invoke(app, ["audit", "--run-id", "e2e_gen", "--out", str(out_dir)])
    assert res_aud.exit_code == 0, res_aud.output

    # 3. Fault-injected run -> exit 3 (BLOCKED), no published_sop.json
    res_fault = runner.invoke(
        app,
        [
            "run",
            "--provider",
            "mock",
            "--fault-scenario",
            "ch03_contradiction",
            "--run-id",
            "e2e_blocked",
            "--out",
            str(out_dir),
        ],
    )
    assert res_fault.exit_code == 3, res_fault.output
    assert "STATUS: BLOCKED" in res_fault.output
    assert not (out_dir / "e2e_blocked" / "published_sop.json").exists()

    # 4. Targeted repair on CH-03 (without fault) resolves defect -> exit 0
    res_repair = runner.invoke(
        app,
        [
            "repair",
            "--provider",
            "mock",
            "--chapters",
            "CH-03",
            "--run-id",
            "e2e_blocked",
            "--out",
            str(out_dir),
        ],
    )
    assert res_repair.exit_code == 0, res_repair.output
    assert "STATUS: PUBLISHABLE" in res_repair.output
    assert (out_dir / "e2e_blocked" / "published_sop.json").exists()

    # 5. Resume on existing valid run reuses checkpoints -> exit 0
    res_resume = runner.invoke(
        app,
        ["resume", "--provider", "mock", "--run-id", "e2e_ok", "--out", str(out_dir)],
    )
    assert res_resume.exit_code == 0, res_resume.output
    events = (out_dir / "e2e_ok" / "run_events.jsonl").read_text(encoding="utf-8")
    assert "CHECKPOINT_REUSED" in events


def test_cli_invalid_provider_returns_exit_2(tmp_path: Path) -> None:
    res = runner.invoke(app, ["run", "--provider", "invalid_llm", "--out", str(tmp_path)])
    assert res.exit_code == 2
