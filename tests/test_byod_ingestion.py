"""Tests for BYOD college document ingestion, PII pre-scan, fingerprint staleness, and CLI --college-docs."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from sop_pipeline.cli import app
from sop_pipeline.config import SOPConfig, load_config
from sop_pipeline.engine import SOPPipelineRunner, make_provider
from sop_pipeline.models import CHAPTER_SPECS, ChapterStatus
from sop_pipeline.rag import BYODValidationError, PIIViolationError, ingest_college_docs_dir

cli_runner = CliRunner()


def test_byod_ingests_md_yaml_and_pdf_with_provenance(tmp_path: Path) -> None:
    import pymupdf

    docs_dir = tmp_path / "college_docs"
    docs_dir.mkdir()

    (docs_dir / "hostel_manual.md").write_text(
        "# Night Duty Protocol\n"
        "After 6:00 PM clinic closure, the night hostel warden dispatches 112 and campus ambulance immediately.\n",
        encoding="utf-8",
    )
    (docs_dir / "campus_profile.yaml").write_text(
        "college_name: Synthetic Engineering College\n"
        "clinic_hours: 08:00-18:00\n"
        "nearest_hospital: District Hospital (12 km)\n"
        "helpline: +91-000-555-0199\n",
        encoding="utf-8",
    )
    pdf_path = docs_dir / "campus_safety.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Section 4: Acute Hostel Crisis\nNever leave student unattended; call 112 immediately.")
    doc.save(pdf_path)
    doc.close()

    chunks, hashes = ingest_college_docs_dir(docs_dir)
    assert len(hashes) == 3
    assert any(c.doc_id == "BYOD_HOSTEL_MANUAL" and c.corpus == "institutional_ops" and c.authority_tier == 3 for c in chunks)
    assert any(c.doc_id == "BYOD_CAMPUS_PROFILE" and "District Hospital" in c.text for c in chunks)
    assert any(c.doc_id == "BYOD_CAMPUS_SAFETY" and c.page_number == 1 for c in chunks)


def test_byod_pii_scanner_blocks_personal_identifiers(tmp_path: Path) -> None:
    docs_dir = tmp_path / "pii_docs"
    docs_dir.mkdir()
    (docs_dir / "bad_roster.txt").write_text(
        "Student Name: Rahul Sharma\nRoll No: 21CS10045\nPersonal Contact: +91-9876543210\nEmail: rahul.sharma@gmail.com\n",
        encoding="utf-8",
    )
    with pytest.raises(PIIViolationError, match="PII_DETECTED"):
        ingest_college_docs_dir(docs_dir)


def test_byod_unsupported_extension_rejected(tmp_path: Path) -> None:
    docs_dir = tmp_path / "bad_ext"
    docs_dir.mkdir()
    (docs_dir / "script.exe").write_text("binary", encoding="utf-8")
    with pytest.raises(BYODValidationError, match="Unsupported file type"):
        ingest_college_docs_dir(docs_dir)


def test_different_college_docs_produce_different_sops_and_invalidate_fingerprint(
    isolated_env: SOPConfig,
    tmp_path: Path,
) -> None:
    college_a = tmp_path / "college_a"
    college_a.mkdir()
    (college_a / "profile.yaml").write_text(
        "college: Urban Tech Institute\n"
        "clinic_hours: 24x7 On-Campus Medical Officer\n"
        "emergency_protocol: Route acute hostel crisis to 24x7 On-Campus Medical Officer and call 112.\n",
        encoding="utf-8",
    )

    college_b = tmp_path / "college_b"
    college_b.mkdir()
    (college_b / "profile.yaml").write_text(
        "college: Rural Engineering Campus\n"
        "clinic_hours: Closes at 6 PM daily\n"
        "emergency_protocol: After 6 PM clinic closure, night warden dispatches 112 ambulance to District Hospital 12 km away.\n",
        encoding="utf-8",
    )

    cfg_a = SOPConfig(
        provider="mock",
        output_dir=isolated_env.output_dir,
        run_id="run_college_a",
        knowledge_base_dir=isolated_env.knowledge_base_dir,
        static_dir=isolated_env.static_dir,
        college_docs_dir=college_a,
    )
    man_a, code_a = SOPPipelineRunner(cfg_a).execute(mode="run", specs=[CHAPTER_SPECS[3]])
    assert code_a == 0
    assert (cfg_a.run_dir / "published_sop.md").exists()
    assert (cfg_a.run_dir / "audit_report.json").exists()
    assert man_a.college_docs_hashes
    text_a = man_a.chapters["CH-04"].draft.steps[0].action

    cfg_b = SOPConfig(
        provider="mock",
        output_dir=isolated_env.output_dir,
        run_id="run_college_b",
        knowledge_base_dir=isolated_env.knowledge_base_dir,
        static_dir=isolated_env.static_dir,
        college_docs_dir=college_b,
    )
    man_b, code_b = SOPPipelineRunner(cfg_b).execute(mode="run", specs=[CHAPTER_SPECS[3]])
    assert code_b == 0
    text_b = man_b.chapters["CH-04"].draft.steps[0].action

    assert text_a != text_b
    assert "Urban Tech Institute" in text_a or "24x7" in text_a
    assert "District Hospital" in text_b or "Rural Engineering Campus" in text_b

    # Editing college_a doc must change fingerprint and regenerate on resume
    old_fp = man_a.chapters["CH-04"].input_fingerprint
    (college_a / "profile.yaml").write_text(
        "college: Urban Tech Institute\n"
        "clinic_hours: 24x7 Medical Officer plus Tele-MANAS 14416\n"
        "emergency_protocol: Updated acute hostel crisis dispatch with 24x7 ambulance bay B.\n",
        encoding="utf-8",
    )
    man_a2, code_a2 = SOPPipelineRunner(cfg_a).execute(mode="resume", specs=[CHAPTER_SPECS[3]])
    assert code_a2 == 0
    assert man_a2.chapters["CH-04"].input_fingerprint != old_fp
    assert "ambulance bay B" in man_a2.chapters["CH-04"].draft.steps[0].action


def test_cli_college_docs_and_pii_exit_code_2(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(Path(__file__).resolve().parents[1])
    out_dir = tmp_path / "outputs"

    clean_docs = tmp_path / "clean_docs"
    clean_docs.mkdir()
    (clean_docs / "manual.md").write_text(
        "# Hostel Emergency\nNight warden calls 112 and Tele-MANAS 14416 immediately.\n",
        encoding="utf-8",
    )
    res_ok = cli_runner.invoke(
        app,
        [
            "run",
            "--provider",
            "mock",
            "--college-docs",
            str(clean_docs),
            "--run-id",
            "byod_cli_ok",
            "--out",
            str(out_dir),
        ],
    )
    assert res_ok.exit_code == 0, res_ok.output
    assert (out_dir / "byod_cli_ok" / "published_sop.md").exists()
    assert (out_dir / "byod_cli_ok" / "audit_report.json").exists()

    pii_docs = tmp_path / "pii_docs"
    pii_docs.mkdir()
    (pii_docs / "student.txt").write_text("Student Name: Priya Verma\nEmail: priya@gmail.com\n", encoding="utf-8")
    res_pii = cli_runner.invoke(
        app,
        [
            "run",
            "--provider",
            "mock",
            "--college-docs",
            str(pii_docs),
            "--run-id",
            "byod_cli_pii",
            "--out",
            str(out_dir),
        ],
    )
    assert res_pii.exit_code == 2


def test_groq_and_gemini_provider_presets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test_dummy_key")
    monkeypatch.setenv("GEMINI_API_KEY", "AIza_test_dummy_key")

    cfg_groq = load_config(cli_overrides={"provider": "groq"})
    p_groq = make_provider(cfg_groq)
    assert p_groq.base_url == "https://api.groq.com/openai/v1"
    assert p_groq.model == "openai/gpt-oss-120b"

    cfg_gem = load_config(cli_overrides={"provider": "gemini"})
    p_gem = make_provider(cfg_gem)
    assert "generativelanguage.googleapis.com" in p_gem.base_url
