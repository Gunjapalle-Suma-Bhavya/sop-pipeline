"""LaTeX source generation and PDF compilation for Campus Crisis Playbooks."""

from __future__ import annotations

import html
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import pymupdf

from sop_pipeline.models import CHAPTER_SPECS, ChapterCheckpoint, ChapterStatus, EvidenceChunk

STATIC_CHAPTER_IDS = {"CH-01", "CH-02", "CH-05"}
_REPO_ROOT = Path(__file__).resolve().parents[3]

_LATEX_REPLACEMENTS: dict[str, str] = {
    "\\": r"\textbackslash{}",
    "{": r"\{",
    "}": r"\}",
    "$": r"\$",
    "&": r"\&",
    "%": r"\%",
    "#": r"\#",
    "_": r"\_",
    "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
}
_LATEX_RE = re.compile("|".join(re.escape(k) for k in _LATEX_REPLACEMENTS))


def escape_latex(text: str) -> str:
    """Escape special LaTeX characters and normalize common punctuation safely."""
    if not text:
        return ""
    # Replace arrows/comparisons with underscore-free tokens before escaping special chars
    normalized = (
        str(text)
        .replace("\r\n", "\n")
        .replace("→", " AEGISARROWTOKEN ")
        .replace("->", " AEGISARROWTOKEN ")
        .replace("≥", " AEGISGETOKEN ")
        .replace("≤", " AEGISLETOKEN ")
        .replace("—", "---")
        .replace("–", "--")
        .replace("“", "``")
        .replace("”", "''")
        .replace("‘", "`")
        .replace("’", "'")
    )
    escaped = _LATEX_RE.sub(lambda m: _LATEX_REPLACEMENTS[m.group(0)], normalized)
    escaped = escaped.replace(" AEGISARROWTOKEN ", r" $\rightarrow$ ")
    escaped = escaped.replace(" AEGISGETOKEN ", r" $\ge$ ")
    escaped = escaped.replace(" AEGISLETOKEN ", r" $\le$ ")
    return escaped


def _find_latex_compiler() -> tuple[str, str] | None:
    """Locate an installed LaTeX engine (pdflatex, xelatex, lualatex, tectonic)."""
    candidates = ["pdflatex", "xelatex", "lualatex", "tectonic"]
    for name in candidates:
        found = shutil.which(name)
        if found:
            return name, found

    # Check common Windows MiKTeX per-user / system install directories
    local_app = os.environ.get("LOCALAPPDATA", "")
    prog_files = os.environ.get("ProgramFiles", r"C:\Program Files")
    win_dirs = [
        Path(local_app) / "Programs" / "MiKTeX" / "miktex" / "bin" / "x64",
        Path(prog_files) / "MiKTeX" / "miktex" / "bin" / "x64",
    ]
    for d in win_dirs:
        for name in ("pdflatex", "xelatex", "lualatex"):
            exe = d / f"{name}.exe"
            if exe.exists():
                return name, str(exe)
    return None


def _normalize_chapters_input(
    chapters: dict[str, ChapterCheckpoint] | dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Normalize chapter checkpoints (Pydantic or JSON dicts) in canonical CH-01..CH-08 order."""
    ordered: list[dict[str, Any]] = []
    for spec in CHAPTER_SPECS:
        raw = chapters.get(spec.id)
        if raw is None:
            continue
        if isinstance(raw, ChapterCheckpoint):
            data = raw.model_dump(mode="json")
        elif isinstance(raw, dict):
            data = raw
        else:
            continue
        ordered.append(data)
    return ordered


def _load_static_bundle(static_dir: Path | None) -> dict[str, dict[str, Any]]:
    """Load canonical static JSON payloads for CH-01, CH-02, and CH-05."""
    base = static_dir if (static_dir and static_dir.exists()) else (_REPO_ROOT / "static_canonical")
    if not base.exists():
        return {}
    mapping = {
        "CH-01": "ch01_core_sequence.json",
        "CH-02": "ch02_legal_baseline.json",
        "CH-05": "ch05_escalation_matrix.json",
    }
    bundle: dict[str, dict[str, Any]] = {}
    for cid, fname in mapping.items():
        fpath = base / fname
        if fpath.exists():
            try:
                data = json.loads(fpath.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    bundle[cid] = data
            except (OSError, json.JSONDecodeError):
                continue
    return bundle


def _load_evidence_lookup(
    *,
    run_id: str,
    kb_dir: Path | None = None,
    college_docs_dir: Path | None = None,
) -> dict[str, EvidenceChunk]:
    """Build chunk_id -> EvidenceChunk lookup across knowledge_base and BYOD college docs."""
    from sop_pipeline.rag import ingest_college_docs_dir, load_corpus_chunks

    by_id: dict[str, EvidenceChunk] = {}
    kb = kb_dir if (kb_dir and kb_dir.exists()) else (_REPO_ROOT / "knowledge_base")
    if kb.exists():
        try:
            for c in load_corpus_chunks(kb):
                by_id[c.chunk_id] = c
        except Exception:
            pass

    byod = college_docs_dir if (college_docs_dir and college_docs_dir.exists()) else (_REPO_ROOT / "inputs" / run_id)
    if byod.exists() and byod.is_dir():
        try:
            byod_chunks, _ = ingest_college_docs_dir(byod)
            for c in byod_chunks:
                by_id[c.chunk_id] = c
        except Exception:
            pass
    return by_id


def render_playbook_latex(
    *,
    run_id: str,
    chapters: dict[str, ChapterCheckpoint] | dict[str, dict[str, Any]],
    aggregate_score: float | None,
    min_chapter_score: float | None,
    overall_status: str = "PUBLISHABLE",
    provider: str = "mock",
    signoff: dict[str, Any] | None = None,
    static_dir: Path | None = None,
    kb_dir: Path | None = None,
    college_docs_dir: Path | None = None,
) -> str:
    """Render a complete, publication-grade LaTeX (.tex) document for the campus playbook."""
    chapter_list = _normalize_chapters_input(chapters)
    passed_count = sum(1 for c in chapter_list if c.get("status") == ChapterStatus.ACCEPTED_PASS.value)
    static_bundle = _load_static_bundle(static_dir)
    evidence_lookup = _load_evidence_lookup(run_id=run_id, kb_dir=kb_dir, college_docs_dir=college_docs_dir)
    all_cited_ids: list[str] = []

    if overall_status == "PUBLISHABLE" and signoff and signoff.get("decision") == "APPROVED":
        status_label = f"APPROVED FOR RELEASE ({signoff.get('reviewer_name', 'Counsellor')})"
    elif overall_status == "PUBLISHABLE":
        status_label = "READY FOR COUNSELLOR REVIEW"
    else:
        status_label = f"UNAPPROVED DRAFT ({overall_status})"

    agg_str = f"{float(aggregate_score):.1f} / 100" if aggregate_score is not None else "Not Scored"
    min_str = f"{float(min_chapter_score):.1f} / 100" if min_chapter_score is not None else "Not Scored"
    prov_label = "Offline Verified Demo" if provider == "mock" else provider.upper()

    lines: list[str] = [
        r"\documentclass[11pt,a4paper]{article}",
        r"\usepackage[T1]{fontenc}",
        r"\usepackage[utf8]{inputenc}",
        r"\usepackage{lmodern}",
        r"\usepackage[margin=0.9in]{geometry}",
        r"\usepackage{parskip}",
        r"\usepackage{enumitem}",
        r"\usepackage{booktabs}",
        r"\usepackage{xcolor}",
        r"\usepackage{fancyhdr}",
        r"\usepackage{titlesec}",
        r"\usepackage[hidelinks]{hyperref}",
        "",
        r"\definecolor{aegisNavy}{HTML}{0F172A}",
        r"\definecolor{aegisBlue}{HTML}{1D4ED8}",
        r"\definecolor{aegisTeal}{HTML}{0F766E}",
        r"\definecolor{aegisMuted}{HTML}{475569}",
        r"\definecolor{aegisLight}{HTML}{F8FAFC}",
        r"\definecolor{aegisWarnBg}{HTML}{FEF2F2}",
        r"\definecolor{aegisWarnBorder}{HTML}{DC2626}",
        "",
        r"\titleformat{\section}{\Large\bfseries\color{aegisNavy}}{\thesection}{0.6em}{}[\vspace{2pt}\color{aegisBlue}\titlerule]",
        r"\pagestyle{fancy}",
        r"\fancyhf{}",
        rf"\lhead{{\small\color{{aegisMuted}}\textsc{{AegisCampus}} $\cdot$ Playbook: \texttt{{{escape_latex(run_id)}}}}}",
        r"\rhead{\small\color{aegisMuted}Emergency: \textbf{112} $\cdot$ Tele-MANAS: \textbf{14416}}",
        r"\cfoot{\small\color{aegisMuted}Page \thepage}",
        r"\renewcommand{\headrulewidth}{0.4pt}",
        r"\renewcommand{\footrulewidth}{0.2pt}",
        "",
        r"\begin{document}",
        r"\thispagestyle{empty}",
        "",
        r"\begin{center}",
        r"{\small\scshape\color{aegisTeal} AegisCampus $\cdot$ Campus Mental Wellness Governance}\\[6pt]",
        r"{\LARGE\bfseries\color{aegisNavy} Campus Mental Wellness Crisis Response Playbook}\\[6pt]",
        rf"{{\large\color{{aegisMuted}} Playbook ID: \texttt{{{escape_latex(run_id)}}}}}",
        r"\end{center}",
        r"\vspace{4pt}",
        r"\noindent\rule{\textwidth}{0.8pt}",
        r"\vspace{6pt}",
        "",
        r"\noindent\begin{tabular}{@{}p{0.34\textwidth}p{0.62\textwidth}@{}}",
        r"\toprule",
        rf"\textbf{{Governance Status}} & \textbf{{{escape_latex(status_label)}}} \\",
        rf"\textbf{{Chapters Passing}} & {passed_count} of {len(CHAPTER_SPECS)} \\",
        rf"\textbf{{Aggregate Audit Score}} & {escape_latex(agg_str)} \\",
        rf"\textbf{{Minimum Chapter Score}} & {escape_latex(min_str)} \\",
        rf"\textbf{{Drafting Engine}} & {escape_latex(prov_label)} \\",
        r"\textbf{Mandatory Helplines} & National Emergency \textbf{112} $\cdot$ Tele-MANAS \textbf{14416} \\",
        r"\bottomrule",
        r"\end{tabular}",
        r"\vspace{10pt}",
        "",
        r"\noindent\fcolorbox{aegisBlue}{aegisLight}{\parbox{\dimexpr\textwidth-2\fboxsep-2\fboxrule\relax}{%",
        r"\small\textbf{\color{aegisBlue} Clinical \& Data Notice:} "
        r"All institutional scenarios and campus contacts in this draft are synthetic unless replaced by verified local "
        r"records. This document supports structured campus coordination and does \emph{not} diagnose, counsel, or replace "
        r"emergency services (\textbf{112}) or qualified clinicians.%",
        r"}}",
        r"\vspace{10pt}",
        "",
        r"\tableofcontents",
        r"\clearpage",
        "",
    ]

    for ch_data in chapter_list:
        cid = str(ch_data.get("chapter_id") or "")
        draft = ch_data.get("draft")
        status = str(ch_data.get("status") or "UNKNOWN")
        audit = ch_data.get("audit") or {}
        rubric = audit.get("rubric") if isinstance(audit, dict) else None
        score_str = (
            f"{float(rubric['total_score']):.1f}/100"
            if isinstance(rubric, dict) and rubric.get("total_score") is not None
            else "Not Scored"
        )
        source_kind = "Locked Statutory Law (Verbatim)" if cid in STATIC_CHAPTER_IDS else "Verified Institutional Guideline"

        if isinstance(draft, dict):
            ch_title = str(draft.get("title") or cid)
            lines.append(rf"\section{{{escape_latex(cid)}: {escape_latex(ch_title)}}}")
            lines.append(
                rf"\noindent{{\small\color{{aegisMuted}}\textbf{{Classification:}} {escape_latex(source_kind)} "
                rf"$\cdot$ \textbf{{Status:}} \texttt{{{escape_latex(status)}}} "
                rf"$\cdot$ \textbf{{Rubric Score:}} {escape_latex(score_str)}}}\par\vspace{{4pt}}"
            )
            summary = str(draft.get("summary") or "").strip()
            if summary:
                lines.append(rf"\noindent\textit{{{escape_latex(summary)}}}\par\vspace{{6pt}}")

            steps = draft.get("steps") or []
            if steps:
                lines.append(r"\begin{enumerate}[leftmargin=1.6em, itemsep=6pt, parsep=2pt]")
                for step in steps:
                    owner = escape_latex(str(step.get("owner") or "Responder"))
                    action = escape_latex(str(step.get("action") or ""))
                    sla = step.get("sla_minutes")
                    contact = step.get("contact")
                    ev_raw = [str(e) for e in (step.get("evidence_ids") or [])]
                    all_cited_ids.extend(ev_raw)
                    ev_ids = [escape_latex(e) for e in ev_raw]

                    meta_parts: list[str] = []
                    if sla is not None:
                        meta_parts.append(rf"SLA: {escape_latex(str(sla))} min")
                    if contact:
                        meta_parts.append(rf"Contact: \texttt{{{escape_latex(str(contact))}}}")
                    joined_meta = r" $\cdot$ ".join(meta_parts)
                    meta_str = rf" \hfill {{\small\color{{aegisTeal}} [{joined_meta}]}}" if meta_parts else ""

                    lines.append(rf"\item \textbf{{{owner}}}{meta_str}\\[2pt]")
                    lines.append(rf"{action}")
                    if ev_ids:
                        lines.append(rf"\\{{\footnotesize\color{{aegisMuted}} Sources: \texttt{{{', '.join(ev_ids)}}}}}")
                lines.append(r"\end{enumerate}")

            prohibited = draft.get("prohibited_actions") or []
            if prohibited:
                lines.append(r"\vspace{4pt}")
                lines.append(r"\noindent\fcolorbox{aegisWarnBorder}{aegisWarnBg}{\parbox{\dimexpr\textwidth-2\fboxsep-2\fboxrule\relax}{%")
                lines.append(r"{\small\bfseries\color{aegisWarnBorder} Prohibited Actions:}")
                lines.append(r"\begin{itemize}[leftmargin=1.4em, itemsep=2pt, topsep=3pt]")
                for p in prohibited:
                    lines.append(rf"\item \small {escape_latex(str(p))}")
                lines.append(r"\end{itemize}%")
                lines.append(r"}}")

            # Inject deterministic canonical reference tables/clauses at zero extra API cost
            static_ch = static_bundle.get(cid)
            if cid == "CH-01" and isinstance(static_ch, dict):
                sla = static_ch.get("mandatory_sla") or {}
                seq = static_ch.get("emergency_sequence") or []
                if sla or seq:
                    lines.append(r"\vspace{6pt}\subsubsection*{Mandatory Response Timelines \& Sequence}")
                    if seq:
                        seq_str = r" $\rightarrow$ ".join(escape_latex(str(s)) for s in seq)
                        lines.append(rf"\noindent\textbf{{Mandatory Sequence:}} {seq_str}\par\vspace{{4pt}}")
                    if sla:
                        lines.extend(
                            [
                                r"\noindent\begin{tabular}{@{}p{0.55\textwidth}p{0.38\textwidth}@{}}",
                                r"\toprule",
                                r"\textbf{Crisis Severity Tier} & \textbf{Maximum Response Time} \\",
                                r"\midrule",
                                rf"Imminent Danger (Self-harm / Medical Emergency) & \textbf{{{escape_latex(str(sla.get('imminent_danger_minutes', 0)))} minutes (Immediate 112)}} \\",
                                rf"Elevated Risk (Acute Distress, Non-Imminent) & \textbf{{{escape_latex(str(sla.get('elevated_risk_minutes', 15)))} minutes}} \\",
                                rf"General Distress (Support \& Counselling Referral) & \textbf{{{escape_latex(str(sla.get('distress_same_day_hours', 4)))} hours (Same Day)}} \\",
                                r"\bottomrule",
                                r"\end{tabular}",
                            ]
                        )

            elif cid == "CH-02" and isinstance(static_ch, dict):
                clauses = static_ch.get("clauses") or []
                if clauses:
                    lines.append(r"\vspace{6pt}\subsubsection*{Mandatory Legal Rights \& Statutory Clauses}")
                    lines.append(r"\begin{itemize}[leftmargin=1.4em, itemsep=5pt]")
                    for cl in clauses:
                        statute = escape_latex(str(cl.get("statute") or cl.get("clause_id") or ""))
                        ctext = escape_latex(str(cl.get("text") or ""))
                        ccit = escape_latex(str(cl.get("citation_id") or ""))
                        all_cited_ids.append(str(cl.get("citation_id") or ""))
                        lines.append(rf"\item \textbf{{{statute}:}} {ctext} {{\footnotesize\color{{aegisMuted}}[\texttt{{{ccit}}}]}}")
                    lines.append(r"\end{itemize}")

            elif cid == "CH-05" and isinstance(static_ch, dict):
                contacts = static_ch.get("contacts") or []
                handoff = static_ch.get("shift_handoff_checklist") or []
                if contacts:
                    lines.append(r"\vspace{6pt}\subsubsection*{24$\times$7 Campus \& Emergency Contact Directory}")
                    lines.extend(
                        [
                            r"\noindent\begin{tabular}{@{}p{0.33\textwidth}p{0.23\textwidth}p{0.22\textwidth}p{0.16\textwidth}@{}}",
                            r"\toprule",
                            r"\textbf{Role / Service} & \textbf{Number} & \textbf{Availability} & \textbf{Tier} \\",
                            r"\midrule",
                        ]
                    )
                    for row in contacts:
                        lines.append(
                            rf"{escape_latex(str(row.get('role', '')))} & "
                            rf"\texttt{{{escape_latex(str(row.get('number', '')))}}} & "
                            rf"{escape_latex(str(row.get('availability', '')))} & "
                            rf"{escape_latex(str(row.get('tier', '')))} \\"
                        )
                    lines.extend([r"\bottomrule", r"\end{tabular}"])
                if handoff:
                    lines.append(r"\vspace{6pt}\subsubsection*{Shift Handoff Verification Checklist}")
                    lines.append(r"\begin{itemize}[leftmargin=1.4em, itemsep=3pt]")
                    for h in handoff:
                        lines.append(rf"\item {escape_latex(str(h))}")
                    lines.append(r"\end{itemize}")
        else:
            lines.append(rf"\section{{{escape_latex(cid)}}}")
            lines.append(
                rf"\noindent{{\small\color{{aegisWarnBorder}}\textbf{{Status:}} \texttt{{{escape_latex(status)}}} "
                r"--- No validated chapter draft available.}"
            )
        lines.append("")

    # Appendix A: Resolve cited evidence & uploaded campus doc excerpts for readability
    unique_cited = [c for c in dict.fromkeys(all_cited_ids) if c in evidence_lookup]
    if unique_cited:
        lines.extend(
            [
                r"\clearpage",
                r"\section*{Appendix A: Referenced Campus Rules \& Source Guidelines}",
                r"\addcontentsline{toc}{section}{Appendix A: Referenced Campus Rules \& Source Guidelines}",
                r"\noindent{\small\color{aegisMuted}Full text of the institutional documents and statutory/clinical sources cited throughout this playbook.}\par\vspace{6pt}",
                r"\begin{itemize}[leftmargin=1.4em, itemsep=6pt]",
            ]
        )
        for cid_ref in unique_cited:
            chunk = evidence_lookup[cid_ref]
            snippet = chunk.text.strip()
            if len(snippet) > 650:
                snippet = snippet[:647].rstrip() + "..."
            lines.append(
                rf"\item \textbf{{\texttt{{{escape_latex(cid_ref)}}}}} "
                rf"{{\small\color{{aegisTeal}}({escape_latex(chunk.doc_id)}, {escape_latex(chunk.section_ref)})}}\\[2pt]"
                rf"{{\small {escape_latex(snippet)}}}"
            )
        lines.append(r"\end{itemize}")
        lines.append("")

    if signoff:
        lines.extend(
            [
                r"\clearpage",
                r"\section*{Counsellor Sign-Off \& Attestation}",
                r"\addcontentsline{toc}{section}{Counsellor Sign-Off \& Attestation}",
                r"\noindent\begin{tabular}{@{}p{0.34\textwidth}p{0.62\textwidth}@{}}",
                r"\toprule",
                rf"\textbf{{Decision}} & \textbf{{{escape_latex(str(signoff.get('decision', '')))}}} \\",
                rf"\textbf{{Reviewer}} & {escape_latex(str(signoff.get('reviewer_name', '')))} ({escape_latex(str(signoff.get('reviewer_role', '')))}) \\",
                rf"\textbf{{Recorded At}} & \texttt{{{escape_latex(str(signoff.get('recorded_at', '')))}}} \\",
                rf"\textbf{{Notes}} & {escape_latex(str(signoff.get('notes') or 'None'))} \\",
                r"\bottomrule",
                r"\end{tabular}",
                "",
            ]
        )

    lines.append(r"\end{document}")
    return "\n".join(lines) + "\n"


def _render_latex_styled_fallback_pdf(
    *,
    pdf_path: Path,
    run_id: str,
    chapters: dict[str, ChapterCheckpoint] | dict[str, dict[str, Any]],
    aggregate_score: float | None,
    min_chapter_score: float | None,
    overall_status: str = "PUBLISHABLE",
    provider: str = "mock",
    signoff: dict[str, Any] | None = None,
) -> None:
    """Render a classic Computer-Modern/serif LaTeX-styled PDF via PyMuPDF Story when pdflatex is unavailable."""
    chapter_list = _normalize_chapters_input(chapters)
    passed_count = sum(1 for c in chapter_list if c.get("status") == ChapterStatus.ACCEPTED_PASS.value)
    if overall_status == "PUBLISHABLE" and signoff and signoff.get("decision") == "APPROVED":
        status_label = f"APPROVED FOR RELEASE ({signoff.get('reviewer_name', 'Counsellor')})"
    elif overall_status == "PUBLISHABLE":
        status_label = "READY FOR COUNSELLOR REVIEW"
    else:
        status_label = f"UNAPPROVED DRAFT ({overall_status})"

    agg_str = f"{float(aggregate_score):.1f} / 100" if aggregate_score is not None else "Not Scored"
    min_str = f"{float(min_chapter_score):.1f} / 100" if min_chapter_score is not None else "Not Scored"
    prov_label = "Offline Verified Demo" if provider == "mock" else provider.upper()

    toc_items = "".join(
        f"<li><b>{html.escape(str(c.get('chapter_id', '')))}</b>: "
        f"{html.escape(str((c.get('draft') or {}).get('title') or c.get('chapter_id', '')))}</li>"
        for c in chapter_list
    )

    sections_html: list[str] = []
    for idx, ch_data in enumerate(chapter_list, start=1):
        cid = str(ch_data.get("chapter_id") or "")
        draft = ch_data.get("draft")
        status = str(ch_data.get("status") or "UNKNOWN")
        audit = ch_data.get("audit") or {}
        rubric = audit.get("rubric") if isinstance(audit, dict) else None
        score_str = (
            f"{float(rubric['total_score']):.1f}/100"
            if isinstance(rubric, dict) and rubric.get("total_score") is not None
            else "Not Scored"
        )
        source_kind = "Locked Statutory Law (Verbatim)" if cid in STATIC_CHAPTER_IDS else "Verified Institutional Guideline"

        if isinstance(draft, dict):
            ch_title = str(draft.get("title") or cid)
            steps_html = ""
            for step in draft.get("steps") or []:
                ev_ids = ", ".join(str(e) for e in (step.get("evidence_ids") or []))
                meta = []
                if step.get("sla_minutes") is not None:
                    meta.append(f"SLA: {step['sla_minutes']} min")
                if step.get("contact"):
                    meta.append(f"Contact: {step['contact']}")
                meta_str = f" <span class='meta'>[{' &middot; '.join(html.escape(m) for m in meta)}]</span>" if meta else ""
                steps_html += (
                    f"<li><b>{html.escape(str(step.get('owner') or 'Responder'))}</b>{meta_str}<br/>"
                    f"{html.escape(str(step.get('action') or ''))}"
                    + (f"<br/><span class='cit'>Sources: {html.escape(ev_ids)}</span>" if ev_ids else "")
                    + "</li>"
                )
            prohibited = draft.get("prohibited_actions") or []
            prohib_html = ""
            if prohibited:
                p_items = "".join(f"<li>{html.escape(str(p))}</li>" for p in prohibited)
                prohib_html = f"<div class='warnbox'><b>Prohibited Actions:</b><ul>{p_items}</ul></div>"

            sections_html.append(
                f"<h2>{idx}&nbsp;&nbsp;{html.escape(cid)}: {html.escape(ch_title)}</h2>"
                f"<p class='chmeta'><b>Classification:</b> {html.escape(source_kind)} &middot; "
                f"<b>Status:</b> {html.escape(status)} &middot; <b>Rubric Score:</b> {html.escape(score_str)}</p>"
                f"<p class='summary'><i>{html.escape(str(draft.get('summary') or ''))}</i></p>"
                f"<ol>{steps_html}</ol>{prohib_html}"
            )
        else:
            sections_html.append(
                f"<h2>{idx}&nbsp;&nbsp;{html.escape(cid)}</h2>"
                f"<p class='warnbox'>Status: {html.escape(status)} — No validated chapter draft available.</p>"
            )

    signoff_html = ""
    if signoff:
        signoff_html = (
            "<h2>Counsellor Sign-Off &amp; Attestation</h2>"
            "<table class='booktabs'>"
            f"<tr><td><b>Decision</b></td><td><b>{html.escape(str(signoff.get('decision', '')))}</b></td></tr>"
            f"<tr><td><b>Reviewer</b></td><td>{html.escape(str(signoff.get('reviewer_name', '')))} "
            f"({html.escape(str(signoff.get('reviewer_role', '')))})</td></tr>"
            f"<tr><td><b>Recorded At</b></td><td>{html.escape(str(signoff.get('recorded_at', '')))}</td></tr>"
            f"<tr><td><b>Notes</b></td><td>{html.escape(str(signoff.get('notes') or 'None'))}</td></tr>"
            "</table>"
        )

    doc_html = f"""
    <html>
    <head>
    <style>
        body {{ font-family: "Times New Roman", Times, serif; font-size: 10.5pt; line-height: 1.42; color: #111827; }}
        .center {{ text-align: center; }}
        .eyebrow {{ font-size: 9pt; letter-spacing: 0.08em; text-transform: uppercase; color: #0f766e; }}
        h1 {{ font-size: 17pt; color: #0f172a; margin: 4pt 0; }}
        .sub {{ font-size: 10.5pt; color: #475569; margin-bottom: 8pt; }}
        hr.title-rule {{ border: 0; border-top: 1pt solid #0f172a; margin: 6pt 0 10pt 0; }}
        table.booktabs {{ width: 100%; border-collapse: collapse; border-top: 1.2pt solid #0f172a; border-bottom: 1.2pt solid #0f172a; margin: 6pt 0 10pt 0; }}
        table.booktabs td {{ padding: 4pt 6pt; vertical-align: top; border-bottom: 0.3pt solid #e2e8f0; }}
        .notice {{ border: 0.8pt solid #1d4ed8; background-color: #f8fafc; padding: 7pt 9pt; font-size: 9.2pt; margin: 8pt 0 12pt 0; }}
        h2 {{ font-size: 13pt; color: #0f172a; border-bottom: 0.7pt solid #1d4ed8; padding-bottom: 2pt; margin-top: 14pt; }}
        .chmeta {{ font-size: 9pt; color: #475569; margin: 2pt 0 5pt 0; }}
        .summary {{ margin: 4pt 0 6pt 0; }}
        ol {{ padding-left: 18pt; }}
        ol li {{ margin-bottom: 6pt; }}
        .meta {{ font-size: 9pt; color: #0f766e; }}
        .cit {{ font-size: 8.5pt; color: #475569; font-family: "Courier New", monospace; }}
        .warnbox {{ border: 0.8pt solid #dc2626; background-color: #fef2f2; padding: 6pt 8pt; font-size: 9.2pt; margin: 6pt 0; }}
        .warnbox ul {{ margin: 3pt 0 0 0; padding-left: 16pt; }}
    </style>
    </head>
    <body>
        <div class="center">
            <div class="eyebrow">AegisCampus &middot; Campus Mental Wellness Governance</div>
            <h1>Campus Mental Wellness Crisis Response Playbook</h1>
            <div class="sub">Playbook ID: {html.escape(run_id)}</div>
        </div>
        <hr class="title-rule"/>
        <table class="booktabs">
            <tr><td><b>Governance Status</b></td><td><b>{html.escape(status_label)}</b></td></tr>
            <tr><td><b>Chapters Passing</b></td><td>{passed_count} of {len(CHAPTER_SPECS)}</td></tr>
            <tr><td><b>Aggregate Audit Score</b></td><td>{html.escape(agg_str)}</td></tr>
            <tr><td><b>Minimum Chapter Score</b></td><td>{html.escape(min_str)}</td></tr>
            <tr><td><b>Drafting Engine</b></td><td>{html.escape(prov_label)}</td></tr>
            <tr><td><b>Mandatory Helplines</b></td><td>National Emergency <b>112</b> &middot; Tele-MANAS <b>14416</b></td></tr>
        </table>
        <div class="notice">
            <b>Clinical &amp; Data Notice:</b> All institutional scenarios and campus contacts in this draft are synthetic
            unless replaced by verified local records. This document supports structured campus coordination and does
            <i>not</i> diagnose, counsel, or replace emergency services (<b>112</b>) or qualified clinicians.
        </div>
        <h3>Contents</h3>
        <ul>{toc_items}</ul>
        {''.join(sections_html)}
        {signoff_html}
    </body>
    </html>
    """

    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    mediabox = pymupdf.paper_rect("a4")
    where = mediabox + (54, 58, -54, -56)
    story = pymupdf.Story(html=doc_html)
    writer = pymupdf.DocumentWriter(str(pdf_path))
    more = 1
    page_num = 0
    while more:
        page_num += 1
        dev = writer.begin_page(mediabox)
        more, _ = story.place(where)
        story.draw(dev, None)
        writer.end_page()
    writer.close()

    # Stamp clean LaTeX-style running header & page numbers via PyMuPDF
    doc = pymupdf.open(str(pdf_path))
    total_pages = len(doc)
    for idx, page in enumerate(doc, start=1):
        if idx > 1:
            page.insert_text(
                (54, 36),
                f"AegisCampus · Playbook: {run_id}",
                fontsize=8.5,
                fontname="tiro",
                color=(0.28, 0.33, 0.41),
            )
            page.insert_text(
                (mediabox.width - 195, 36),
                "Emergency: 112 · Tele-MANAS: 14416",
                fontsize=8.5,
                fontname="tiro",
                color=(0.28, 0.33, 0.41),
            )
            page.draw_line((54, 42), (mediabox.width - 54, 42), color=(0.75, 0.8, 0.88), width=0.5)
        page.insert_text(
            (mediabox.width / 2 - 28, mediabox.height - 30),
            f"Page {idx} of {total_pages}",
            fontsize=8.5,
            fontname="tiro",
            color=(0.28, 0.33, 0.41),
        )
    tmp_out = pdf_path.with_suffix(".tmp.pdf")
    doc.save(str(tmp_out))
    doc.close()
    shutil.move(str(tmp_out), str(pdf_path))


def compile_latex_to_pdf(tex_path: Path, pdf_path: Path) -> tuple[bool, str]:
    """Compile a .tex file to PDF using an installed LaTeX engine when available.

    Returns ``(True, engine_name)`` if compiled by a native LaTeX binary, or
    ``(False, "unavailable")`` if no LaTeX compiler is installed on the host.
    """
    compiler = _find_latex_compiler()
    if compiler is None:
        return False, "unavailable"

    engine_name, exe_path = compiler
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_dir_path = Path(tmpdir)
        work_tex = tmp_dir_path / tex_path.name
        shutil.copy2(tex_path, work_tex)

        if engine_name == "tectonic":
            cmd = [exe_path, str(work_tex), "--outdir", str(tmp_dir_path)]
            passes = 1
        else:
            cmd = [
                exe_path,
                "-interaction=nonstopmode",
                "-halt-on-error",
                "-output-directory",
                str(tmp_dir_path),
                str(work_tex),
            ]
            passes = 2

        env = os.environ.copy()
        env["MIKTEX_ENABLE_INSTALLER"] = "f"
        for _ in range(passes):
            try:
                proc = subprocess.run(
                    cmd,
                    cwd=str(tmp_dir_path),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=15,
                    env=env,
                )
            except subprocess.TimeoutExpired:
                return False, f"{engine_name}_timeout"
            except OSError:
                return False, f"{engine_name}_os_error"
            if proc.returncode != 0:
                return False, f"{engine_name}_failed"

        compiled = tmp_dir_path / f"{tex_path.stem}.pdf"
        if not compiled.exists():
            return False, f"{engine_name}_missing_output"
        shutil.copy2(compiled, pdf_path)
        return True, engine_name


def generate_playbook_latex_and_pdf(
    *,
    run_dir: Path,
    run_id: str,
    chapters: dict[str, ChapterCheckpoint] | dict[str, dict[str, Any]],
    aggregate_score: float | None,
    min_chapter_score: float | None,
    overall_status: str = "PUBLISHABLE",
    provider: str = "mock",
    signoff: dict[str, Any] | None = None,
    static_dir: Path | None = None,
    kb_dir: Path | None = None,
    college_docs_dir: Path | None = None,
) -> tuple[Path, Path, str]:
    """Generate ``published_sop.tex`` and compile/render ``published_sop.pdf``.

    Returns ``(tex_path, pdf_path, engine_used)``.
    """
    run_dir.mkdir(parents=True, exist_ok=True)
    tex_path = run_dir / "published_sop.tex"
    pdf_path = run_dir / "published_sop.pdf"

    tex_source = render_playbook_latex(
        run_id=run_id,
        chapters=chapters,
        aggregate_score=aggregate_score,
        min_chapter_score=min_chapter_score,
        overall_status=overall_status,
        provider=provider,
        signoff=signoff,
        static_dir=static_dir,
        kb_dir=kb_dir,
        college_docs_dir=college_docs_dir,
    )
    tex_path.write_text(tex_source, encoding="utf-8")

    compiled, engine = compile_latex_to_pdf(tex_path, pdf_path)
    if not compiled:
        _render_latex_styled_fallback_pdf(
            pdf_path=pdf_path,
            run_id=run_id,
            chapters=chapters,
            aggregate_score=aggregate_score,
            min_chapter_score=min_chapter_score,
            overall_status=overall_status,
            provider=provider,
            signoff=signoff,
        )
        engine = "pymupdf-latex-fallback"
    return tex_path, pdf_path, engine
