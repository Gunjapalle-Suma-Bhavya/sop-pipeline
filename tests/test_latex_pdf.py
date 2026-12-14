"""Tests for LaTeX playbook rendering and PDF generation."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pymupdf

from sop_pipeline.config import SOPConfig
from sop_pipeline.engine import SOPPipelineRunner
from sop_pipeline.utils.latex_pdf import (
    compile_latex_to_pdf,
    escape_latex,
    generate_playbook_latex_and_pdf,
    render_playbook_latex,
)


def test_escape_latex_handles_special_chars_and_arrows() -> None:
    raw = r"Risk -> Stabilize & 100% safe #1 _test_ ~ ^ $100 \path"
    escaped = escape_latex(raw)
    assert r"$\rightarrow$" in escaped
    assert r"\&" in escaped
    assert r"\%" in escaped
    assert r"\#" in escaped
    assert r"\_" in escaped
    assert r"\$" in escaped
    assert r"\textbackslash{}" in escaped
    assert "AEGISARROWTOKEN" not in escaped


def test_pipeline_run_produces_latex_and_readable_pdf(isolated_env: SOPConfig) -> None:
    cfg = SOPConfig(
        provider="mock",
        output_dir=isolated_env.output_dir,
        run_id="latex_pdf_smoke",
        knowledge_base_dir=isolated_env.knowledge_base_dir,
        static_dir=isolated_env.static_dir,
    )
    manifest, code = SOPPipelineRunner(cfg).execute(mode="run")
    assert code == 0

    tex_path = cfg.run_dir / "published_sop.tex"
    pdf_path = cfg.run_dir / "published_sop.pdf"
    assert tex_path.exists()
    assert pdf_path.exists()

    tex_src = tex_path.read_text(encoding="utf-8")
    assert r"\documentclass[11pt,a4paper]{article}" in tex_src
    assert r"\tableofcontents" in tex_src
    assert "CH-01" in tex_src

    doc = pymupdf.open(str(pdf_path))
    try:
        assert len(doc) >= 20
        full_text = "\n".join(page.get_text() for page in doc)
        assert "Campus Mental Wellness Crisis Response Playbook" in full_text
        assert "CH-01" in full_text
        assert "14416" in full_text
        assert "Appendix C: Anonymized Incident Intake Worksheet" in full_text
    finally:
        doc.close()


def test_render_playbook_latex_includes_signoff_when_present(tmp_path: Path) -> None:
    tex = render_playbook_latex(
        run_id="signoff_doc",
        chapters={},
        aggregate_score=95.0,
        min_chapter_score=90.0,
        overall_status="PUBLISHABLE",
        signoff={
            "decision": "APPROVED",
            "reviewer_name": "Dr. A. Rao",
            "reviewer_role": "Campus Counsellor",
            "recorded_at": "2026-12-13T12:00:00Z",
            "notes": "Verified contacts.",
        },
    )
    assert "Counsellor Sign-Off" in tex
    assert "Dr. A. Rao" in tex
    assert "APPROVED" in tex


def test_compile_latex_disables_miktex_installer_and_falls_back_on_timeout(
    tmp_path: Path, monkeypatch
) -> None:
    import sop_pipeline.utils.latex_pdf as latex_pdf_mod

    observed: dict[str, object] = {}

    def fake_run(cmd, **kwargs):
        observed["env"] = kwargs.get("env")
        observed["timeout"] = kwargs.get("timeout")
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=15)

    monkeypatch.setattr(latex_pdf_mod, "_find_latex_compiler", lambda: ("pdflatex", "pdflatex"))
    monkeypatch.setattr(latex_pdf_mod.subprocess, "run", fake_run)

    tex_path = tmp_path / "sample.tex"
    pdf_path = tmp_path / "sample.pdf"
    tex_path.write_text(r"\documentclass{article}\begin{document}Hi\end{document}", encoding="utf-8")

    ok, engine = compile_latex_to_pdf(tex_path, pdf_path)
    assert ok is False
    assert engine == "pdflatex_timeout"
    assert observed["timeout"] == 15
    assert isinstance(observed["env"], dict)
    assert observed["env"].get("MIKTEX_ENABLE_INSTALLER") == "f"

    _, fallback_pdf, fallback_engine = generate_playbook_latex_and_pdf(
        run_dir=tmp_path / "fallback_run",
        run_id="fallback_run",
        chapters={},
        aggregate_score=90.0,
        min_chapter_score=85.0,
    )
    assert fallback_engine == "pymupdf-latex-fallback"
    assert fallback_pdf.exists()
    doc = pymupdf.open(str(fallback_pdf))
    try:
        assert len(doc) >= 1
    finally:
        doc.close()
