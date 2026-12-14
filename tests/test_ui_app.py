"""Unit and Streamlit AppTest verification for PRD v2.0 Operator Control Panel (ui/app.py)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from sop_pipeline.config import SOPConfig
from sop_pipeline.engine import SOPPipelineRunner
from sop_pipeline.providers import FaultInjectingMockProvider

PROJECT_ROOT = Path(__file__).resolve().parents[1]
UI_APP_PATH = PROJECT_ROOT / "ui" / "app.py"


def _load_ui_module():
    spec = importlib.util.spec_from_file_location("sop_ui_app", UI_APP_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_run_name_validation_and_uploaded_file_saving(tmp_path: Path) -> None:
    ui = _load_ui_module()

    assert ui.validate_run_name("rgukt_01-test") == "rgukt_01-test"
    for bad in ("", "../etc", "run;rm", "run name", "a/b", "x" * 41):
        with pytest.raises(ValueError):
            ui.validate_run_name(bad)

    class FakeUpload:
        def __init__(self, name: str, data: bytes) -> None:
            self.name = name
            self._data = data

        def getvalue(self) -> bytes:
            return self._data

    saved_dir = ui.save_uploaded_college_docs(
        [FakeUpload("hostel manual.md", b"# Hostel\nCall 112 immediately.")],
        "rgukt_01",
        inputs_dir=tmp_path,
    )
    assert saved_dir is not None
    assert (saved_dir / "hostel_manual.md").exists()

    with pytest.raises(ValueError, match="Unsupported"):
        ui.save_uploaded_college_docs([FakeUpload("evil.exe", b"mz")], "rgukt_01", inputs_dir=tmp_path)


def test_scorecard_table_resilience_and_citation_resolution(isolated_env: SOPConfig, tmp_path: Path) -> None:
    ui = _load_ui_module()

    # Corrupt file handling
    bad_dir = tmp_path / "broken_run"
    bad_dir.mkdir(parents=True)
    (bad_dir / "CH-01.json").write_text("{corrupt", encoding="utf-8")
    rows = ui.build_scorecard_table(None, bad_dir)
    assert len(rows) == 8
    assert rows[0]["Status"] == "MISSING"

    # Real run with BYOD docs -> citations resolve from both KB and inputs/<run_id>
    byod_dir = tmp_path / "inputs" / "ui_byod_test"
    byod_dir.mkdir(parents=True)
    (byod_dir / "campus.md").write_text("# Clinic\nCampus clinic is open 24x7 with counsellor on call.\n", encoding="utf-8")

    cfg = SOPConfig(
        provider="mock",
        output_dir=isolated_env.output_dir,
        run_id="ui_byod_test",
        knowledge_base_dir=isolated_env.knowledge_base_dir,
        static_dir=isolated_env.static_dir,
        college_docs_dir=byod_dir,
    )
    manifest, code = SOPPipelineRunner(cfg).execute(mode="run")
    assert code == 0

    cit_map = ui.resolve_citation_passages(
        "ui_byod_test",
        inputs_dir=tmp_path / "inputs",
        kb_dir=isolated_env.knowledge_base_dir,
    )
    assert any(k.startswith("CIT:BYOD_CAMPUS") for k in cit_map)
    assert "CIT:MHCA2017:p15:sec23" in cit_map


def test_human_signoff_blocked_vs_publishable(isolated_env: SOPConfig) -> None:
    ui = _load_ui_module()

    # Blocked run refuses human sign-off
    blocked_cfg = SOPConfig(
        provider="mock",
        output_dir=isolated_env.output_dir,
        run_id="blocked_signoff",
        knowledge_base_dir=isolated_env.knowledge_base_dir,
        static_dir=isolated_env.static_dir,
        fault_scenario="placeholder",
    )
    SOPPipelineRunner(
        blocked_cfg,
        provider=FaultInjectingMockProvider(fault_scenario="placeholder"),
    ).execute(mode="run")

    with pytest.raises(ValueError, match="BLOCKED"):
        ui.record_human_signoff(
            run_dir=blocked_cfg.run_dir,
            reviewer_name="Dr. A. Rao",
            reviewer_role="Campus Counsellor",
            decision="APPROVED",
            notes="",
            checklist_confirmed=True,
        )

    # Publishable run records human_signoff.json + HUMAN_SIGNOFF_RECORDED event
    ok_cfg = SOPConfig(
        provider="mock",
        output_dir=isolated_env.output_dir,
        run_id="ok_signoff",
        knowledge_base_dir=isolated_env.knowledge_base_dir,
        static_dir=isolated_env.static_dir,
    )
    SOPPipelineRunner(ok_cfg).execute(mode="run")
    res = ui.record_human_signoff(
        run_dir=ok_cfg.run_dir,
        reviewer_name="Dr. A. Rao",
        reviewer_role="Campus Counsellor",
        decision="APPROVED",
        notes="Verified all 8 chapters.",
        checklist_confirmed=True,
    )
    assert res["decision"] == "APPROVED"
    assert (ok_cfg.run_dir / "human_signoff.json").exists()
    events = (ok_cfg.run_dir / "run_events.jsonl").read_text(encoding="utf-8")
    assert "HUMAN_SIGNOFF_RECORDED" in events
    manifest_data = json.loads((ok_cfg.run_dir / "run_manifest.json").read_text(encoding="utf-8"))
    assert manifest_data["human_approved_by"] == "Dr. A. Rao (Campus Counsellor)"


def test_streamlit_control_panel_apptest_smoke() -> None:
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(str(UI_APP_PATH), default_timeout=30)
    at.run()
    assert not at.exception
    assert len(at.tabs) == 4
    assert len(at.chat_input) == 0  # PRD Section 9: No Chatbot UI
