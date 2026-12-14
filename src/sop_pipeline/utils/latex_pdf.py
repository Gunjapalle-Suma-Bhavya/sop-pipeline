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

_RUBRIC_KEYS: tuple[str, ...] = (
    "schema_completeness",
    "legal_accuracy",
    "clinical_safety",
    "evidence_integrity",
    "static_fidelity",
    "cross_chapter_consistency",
    "operational_clarity",
)

_TRIAGE_MATRIX_ROWS: list[tuple[str, str, str, str]] = [
    (
        "Tier 1: Early Distress",
        "Within 4 hours (Same Day)",
        "Withdrawal, sleep disruption, missed classes, or mild anxiety without self-harm intent.",
        "Offer calm private support, notify Faculty Advisor/Warden, schedule Student Wellness Centre check-in.",
    ),
    (
        "Tier 2: Elevated Risk",
        "Within 15 minutes",
        "Acute emotional crisis, hopelessness, panic, or passive ideation without imminent physical danger.",
        "Stay with student, notify On-Call Counsellor (+91-000-555-0103) or Tele-MANAS (14416), inform Warden.",
    ),
    (
        "Tier 3: Imminent Danger",
        "0 minutes (Immediate)",
        "Active self-harm, suicidal intent/means, medical emergency, or acute disorientation.",
        "Never leave student alone, remove hazards, call 112 + Campus Medical Officer (+91-000-555-0102) immediately.",
    ),
]

_CALL_SCRIPT_STEPS: list[str] = [
    "State your exact campus name, building/hostel block, floor, and room number first so emergency dispatch cannot lose location on call drop.",
    "Report observable physical facts only (e.g., acute panic, suspected ingestion, superficial injury) — non-clinical staff must never state psychiatric diagnoses.",
    "Confirm whether a staff member is staying continuously with the student and confirm ambulance gate entry clearance with Campus Security.",
    "Request a Tele-MANAS (14416) clinical bridge if immediate psychiatric stabilization guidance is needed while medical transport is en route.",
    "Record the exact call timestamp, operator reference number, and receiving responder name in the sealed Incident Intake Log.",
]

_INTAKE_WORKSHEET_ROWS: list[tuple[str, str]] = [
    ("Anonymized Case ID", "[Assign sequential code, e.g., AC-2026-____]"),
    ("Date & Time Reported", "[DD/MM/YYYY  HH:MM IST]"),
    ("Campus Location", "[Hostel Block / Classroom / Lab / Clinic]"),
    ("Triage Level Assigned", "[Tier 1 (4h)  /  Tier 2 (15m)  /  Tier 3 (0m Immediate)]"),
    ("First Responder & Role", "[Name / Duty Designation / Shift]"),
    ("112 / Medical Dispatch Time", "[HH:MM IST — Ambulance / CMO Ext.]"),
    ("Tele-MANAS / Counsellor Call", "[14416 / On-Call Counsellor Notification Time]"),
    ("Nominated Rep Notification", "[Name & Relationship — MHCA Sec. 14 / 94 Consent Status]"),
    ("Shift Handoff Acknowledgement", "[Incoming Duty Warden / Counsellor Signature & Time]"),
]

_TRANSFER_CHECKLIST: list[str] = [
    "Continuous adult/responder accompaniment confirmed until hospital triage handoff completes.",
    "Vital observations and non-diagnostic factual timeline attached in sealed envelope.",
    "Emergency contact / nominated representative informed with student dignity and MHCA Sec. 23 confidentiality.",
    "Zero punitive disciplinary paperwork or public group-chat messages created.",
    "Follow-up medical leave protection and phased return-to-campus plan logged for Academic Dean review.",
]

_ROLE_PLAYCARDS: list[tuple[str, list[str]]] = [
    (
        "Hostel Warden / Duty Caretaker",
        [
            "Approach visibly distressed residents calmly in a quiet space; never lock doors or leave an acutely distressed student alone.",
            "Call 112 (0 min) and Campus Medical Officer (+91-000-555-0102) immediately for self-harm or medical emergencies.",
            "Record shift handoffs on the Duty Register without broadcasting student identity on hostel WhatsApp groups.",
        ],
    ),
    (
        "Faculty Advisor / Lab Instructor",
        [
            "Notice prolonged absenteeism, acute panic, or sudden drop in academic engagement; check in privately without diagnosing.",
            "For lab or classroom safety hazards, clear bystanders calmly, secure dangerous materials, and summon Medical Officer / Security.",
            "Coordinate zero-stigma academic accommodations and medical leave via Academic Dean & Student Wellness Centre.",
        ],
    ),
    (
        "Campus Security & Gate Dispatch",
        [
            "Clear campus main gates immediately upon ambulance or 112 dispatch call and escort emergency vehicles directly to block entry.",
            "Prevent bystanders from filming or crowding during rescue operations; enforce strict perimeter privacy.",
            "Maintain verified 24x7 radio/telephone continuity with Chief Hostel Warden (+91-000-555-0101).",
        ],
    ),
    (
        "Campus Counsellor / Wellness Team",
        [
            "Execute clinical triage within 15 minutes for Tier 2 alerts and coordinate DMHP/hospital handoff for Tier 3 crises.",
            "Bridge after-hours or surge calls directly with Tele-MANAS (14416 / 1-800-891-4416) and nominated representatives.",
            "Store all clinical intake records inside encrypted role-restricted counselling registries per MHCA 2017 Sec. 23.",
        ],
    ),
]

_REINTEGRATION_WORKSHEET_ROWS: list[tuple[str, str]] = [
    ("Medical & Wellness Clearance", "[Qualified MHP / Treating Physician Fit-to-Return Confirmation]"),
    ("Academic Leave Protection", "[Zero disciplinary penalty · Makeup exam / attendance waiver approved]"),
    ("Designated Faculty Mentor", "[Assigned check-in schedule: Week 1, Week 2, Week 4]"),
    ("Hostel Room / Support Plan", "[Quiet accommodation or buddy-support preference per student consent]"),
    ("Annual SOP Audit Date", "[Scheduled post-incident debrief & annual committee audit date]"),
]

_COMPLIANCE_MATRIX_ROWS: list[tuple[str, str, str]] = [
    ("MHCA 2017 Sec. 115", "Decriminalized non-punitive care & rehabilitation duty", "CH-02, CH-04, CH-07"),
    ("MHCA 2017 Sec. 4 & 94/97", "Capacity presumption, emergency consent, zero seclusion", "CH-02, CH-04, CH-06"),
    ("MHCA 2017 Sec. 23", "Strict confidentiality & restricted clinical disclosure", "CH-02, CH-07"),
    ("SC 2025 INSC 893 & 2026 INSC 62", "24x7 crisis pathway & academic leave protection", "CH-01, CH-02, CH-08"),
    ("MoHFW Tele-MANAS & UMMEED", "14416 national bridge & early warning gatekeeper triage", "CH-01, CH-03, CH-05"),
    ("WHO LIVE LIFE", "Safe postvention & non-sensational campus communication", "CH-08"),
]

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
        r"\usepackage[margin=0.85in]{geometry}",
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
        r"\vspace*{1.2cm}",
        r"\begin{center}",
        r"{\small\scshape\color{aegisTeal} AegisCampus $\cdot$ Campus Mental Wellness Governance}\\[10pt]",
        r"{\LARGE\bfseries\color{aegisNavy} Campus Mental Wellness Crisis Response Playbook}\\[10pt]",
        rf"{{\large\color{{aegisMuted}} Operational Safety Handbook $\cdot$ Playbook ID: \texttt{{{escape_latex(run_id)}}}}}",
        r"\end{center}",
        r"\vspace{14pt}",
        r"\noindent\rule{\textwidth}{0.8pt}",
        r"\vspace{14pt}",
        "",
        r"\noindent\begin{tabular}{@{}p{0.34\textwidth}p{0.62\textwidth}@{}}",
        r"\toprule",
        rf"\textbf{{Governance Status}} & \textbf{{{escape_latex(status_label)}}} \\",
        rf"\textbf{{Chapters Passing}} & {passed_count} of {len(CHAPTER_SPECS)} \\",
        rf"\textbf{{Aggregate Audit Score}} & {escape_latex(agg_str)} \\",
        rf"\textbf{{Minimum Chapter Score}} & {escape_latex(min_str)} \\",
        rf"\textbf{{Drafting Engine}} & {escape_latex(prov_label)} \\",
        r"\textbf{Mandatory Helplines} & National Emergency \textbf{112} $\cdot$ Tele-MANAS \textbf{14416} \\",
        r"\textbf{Scope of Use} & Hostels, Classrooms, Laboratories, Clinic \& After-Hours Security \\",
        r"\bottomrule",
        r"\end{tabular}",
        r"\vspace{18pt}",
        "",
        r"\noindent\fcolorbox{aegisBlue}{aegisLight}{\parbox{\dimexpr\textwidth-2\fboxsep-2\fboxrule\relax}{%",
        r"\small\textbf{\color{aegisBlue} Clinical \& Data Notice:} "
        r"All institutional scenarios and campus contacts in this draft are synthetic unless replaced by verified local "
        r"records. This document supports structured campus coordination and does \emph{not} diagnose, counsel, or replace "
        r"emergency services (\textbf{112}) or qualified clinicians.%",
        r"}}",
        r"\clearpage",
        "",
        r"\section*{Executive Governance Scorecard}",
        r"\addcontentsline{toc}{section}{Executive Governance Scorecard}",
        r"\noindent{\small\color{aegisMuted}Chapter-by-chapter audit summary verified against schema, citation, static integrity, and safety gates.}\par\vspace{8pt}",
        r"\noindent\begin{tabular}{@{}p{0.10\textwidth}p{0.44\textwidth}p{0.24\textwidth}p{0.14\textwidth}@{}}",
        r"\toprule",
        r"\textbf{ID} & \textbf{Chapter Title} & \textbf{Status} & \textbf{Score} \\",
        r"\midrule",
    ]
    for ch_row in chapter_list:
        rcid = str(ch_row.get("chapter_id") or "")
        rdraft = ch_row.get("draft")
        rtitle = str((rdraft or {}).get("title") or rcid)
        rstatus = str(ch_row.get("status") or "UNKNOWN")
        raudit = ch_row.get("audit") or {}
        rrub = raudit.get("rubric") if isinstance(raudit, dict) else None
        rscore = (
            f"{float(rrub['total_score']):.1f}/100"
            if isinstance(rrub, dict) and rrub.get("total_score") is not None
            else "Not Scored"
        )
        lines.append(
            rf"\texttt{{{escape_latex(rcid)}}} & {escape_latex(rtitle)} & \texttt{{{escape_latex(rstatus)}}} & {escape_latex(rscore)} \\"
        )
    lines.extend(
        [
            r"\bottomrule",
            r"\end{tabular}",
            r"\clearpage",
            "",
            r"\tableofcontents",
            r"\clearpage",
            "",
            r"\section*{Quick-Reference Emergency Action Card}",
            r"\addcontentsline{toc}{section}{Quick-Reference Emergency Action Card}",
            r"\noindent\textbf{Mandatory 5-Step Emergency Sequence:} "
            r"Assess Risk $\rightarrow$ Stabilize \& Never Leave Alone $\rightarrow$ Call \textbf{112} "
            r"$\rightarrow$ Bridge to Campus Counsellor or Tele-MANAS (\textbf{14416}) $\rightarrow$ Notify Duty Warden.\par\vspace{8pt}",
            r"\noindent\begin{tabular}{@{}p{0.18\textwidth}p{0.15\textwidth}p{0.28\textwidth}p{0.31\textwidth}@{}}",
            r"\toprule",
            r"\textbf{Severity Tier} & \textbf{Max SLA} & \textbf{Observable Triggers} & \textbf{Immediate Action} \\",
            r"\midrule",
        ]
    )
    for tier, max_sla, triggers, action_txt in _TRIAGE_MATRIX_ROWS:
        lines.append(
            rf"\textbf{{{escape_latex(tier)}}} & {escape_latex(max_sla)} & {escape_latex(triggers)} & {escape_latex(action_txt)} \\"
        )
    lines.extend(
        [
            r"\bottomrule",
            r"\end{tabular}",
            r"\vspace{10pt}",
            r"\subsection*{Core 24$\times$7 Helpline Numbers}",
            r"\begin{itemize}[leftmargin=1.4em, itemsep=4pt]",
            r"\item \textbf{National Emergency Services (Ambulance / Police):} \texttt{112} (0-minute dispatch in imminent danger)",
            r"\item \textbf{Tele-MANAS National Mental Health Helpline:} \texttt{14416} / \texttt{1-800-891-4416} (24$\times$7 free triage support)",
            r"\item \textbf{Campus Helplines:} Verify institutional extensions in Chapter \texttt{CH-05} before desk posting.",
            r"\end{itemize}",
            r"\clearpage",
            "",
            r"\section*{Role-Based Campus Action Playcards}",
            r"\addcontentsline{toc}{section}{Role-Based Campus Action Playcards}",
            r"\noindent{\small\color{aegisMuted}Concise desk duties for each campus responder role during an active crisis.}\par\vspace{6pt}",
        ]
    )
    for role_title, bullets in _ROLE_PLAYCARDS:
        lines.append(rf"\subsection*{{{escape_latex(role_title)}}}")
        lines.append(r"\begin{itemize}[leftmargin=1.4em, itemsep=3pt]")
        for b in bullets:
            lines.append(rf"\item {escape_latex(b)}")
        lines.append(r"\end{itemize}")
    lines.extend([r"\clearpage", ""])

    for ch_idx, ch_data in enumerate(chapter_list):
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
        if ch_idx > 0:
            lines.append(r"\clearpage")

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
                lines.append(r"\subsection*{Operational Action Steps}")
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

                # Role Responsibility Summary Table for fast field scanning
                lines.append(r"\subsection*{Role Ownership \& SLA Summary}")
                lines.extend(
                    [
                        r"\noindent\begin{tabular}{@{}p{0.08\textwidth}p{0.34\textwidth}p{0.14\textwidth}p{0.36\textwidth}@{}}",
                        r"\toprule",
                        r"\textbf{Step} & \textbf{Responsible Role} & \textbf{Target SLA} & \textbf{Primary Contact / Source} \\",
                        r"\midrule",
                    ]
                )
                for step in steps:
                    s_ord = escape_latex(str(step.get("order") or ""))
                    s_owner = escape_latex(str(step.get("owner") or ""))
                    s_sla = f"{step['sla_minutes']} min" if step.get("sla_minutes") is not None else "Policy"
                    s_contact = str(step.get("contact") or ", ".join(step.get("evidence_ids") or [])[:32])
                    lines.append(
                        rf"\texttt{{{s_ord}}} & {s_owner} & {escape_latex(s_sla)} & \texttt{{{escape_latex(s_contact)}}} \\"
                    )
                lines.extend([r"\bottomrule", r"\end{tabular}", r"\vspace{6pt}"])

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
                    lines.append(r"\vspace{6pt}\subsection*{Mandatory Response Timelines \& Sequence}")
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
                    lines.append(r"\vspace{6pt}\subsection*{Mandatory Legal Rights \& Statutory Clauses}")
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
                    lines.append(r"\vspace{6pt}\subsection*{24$\times$7 Campus \& Emergency Contact Directory}")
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
                    lines.append(r"\vspace{6pt}\subsection*{Shift Handoff Verification Checklist}")
                    lines.append(r"\begin{itemize}[leftmargin=1.4em, itemsep=3pt]")
                    for h in handoff:
                        lines.append(rf"\item {escape_latex(str(h))}")
                    lines.append(r"\end{itemize}")

            if isinstance(rubric, dict):
                lines.append(r"\vspace{6pt}\subsection*{7-Parameter Safety \& Quality Audit Verification}")
                lines.extend(
                    [
                        r"\noindent\begin{tabular}{@{}p{0.28\textwidth}p{0.14\textwidth}p{0.52\textwidth}@{}}",
                        r"\toprule",
                        r"\textbf{Rubric Criterion} & \textbf{Score} & \textbf{Verification Rationale} \\",
                        r"\midrule",
                    ]
                )
                for rk in _RUBRIC_KEYS:
                    ritem = rubric.get(rk)
                    if not isinstance(ritem, dict):
                        continue
                    rparam = escape_latex(str(ritem.get("parameter") or rk))
                    rval = f"{float(ritem.get('score') or 0):.1f}/{float(ritem.get('weight') or 0):.0f}"
                    rrat = escape_latex(str(ritem.get("rationale") or ""))
                    lines.append(rf"{rparam} & \texttt{{{escape_latex(rval)}}} & {rrat} \\")
                lines.extend([r"\bottomrule", r"\end{tabular}"])
        else:
            lines.append(rf"\section{{{escape_latex(cid)}}}")
            lines.append(
                rf"\noindent{{\small\color{{aegisWarnBorder}}\textbf{{Status:}} \texttt{{{escape_latex(status)}}} "
                r"--- No validated chapter draft available.}"
            )
        lines.append("")

    # Appendix A: Full text of referenced campus & statutory sources
    unique_cited = [c for c in dict.fromkeys(all_cited_ids) if c in evidence_lookup]
    if unique_cited:
        lines.extend(
            [
                r"\clearpage",
                r"\section*{Appendix A: Referenced Campus Rules \& Source Guidelines}",
                r"\addcontentsline{toc}{section}{Appendix A: Referenced Campus Rules \& Source Guidelines}",
                r"\noindent{\small\color{aegisMuted}Verified text of institutional rules, approved checklists, and statutory guidelines cited throughout this playbook.}\par\vspace{6pt}",
                r"\begin{itemize}[leftmargin=1.4em, itemsep=8pt]",
            ]
        )
        for cid_ref in unique_cited:
            chunk = evidence_lookup[cid_ref]
            snippet = chunk.text.strip()
            if len(snippet) > 1200:
                snippet = snippet[:1197].rstrip() + "..."
            lines.append(
                rf"\item \textbf{{\texttt{{{escape_latex(cid_ref)}}}}} "
                rf"{{\small\color{{aegisTeal}}({escape_latex(chunk.doc_id)}, Page {chunk.page_number}, {escape_latex(chunk.section_ref)})}}\\[2pt]"
                rf"{{\small {escape_latex(snippet)}}}"
            )
        lines.append(r"\end{itemize}")
        lines.append("")

    # Appendix B: Printable Field Call Scripts, Incident Intake & Hospital Transfer Worksheets
    lines.extend(
        [
            r"\clearpage",
            r"\section*{Appendix B: Printable Field Scripts \& Incident Worksheets}",
            r"\addcontentsline{toc}{section}{Appendix B: Printable Field Scripts \& Incident Worksheets}",
            r"\subsection*{B.1 Mandatory 112 / Tele-MANAS Escalation Call Script}",
            r"\begin{enumerate}[leftmargin=1.6em, itemsep=4pt]",
        ]
    )
    for cs in _CALL_SCRIPT_STEPS:
        lines.append(rf"\item {escape_latex(cs)}")
    lines.extend(
        [
            r"\end{enumerate}",
            r"\vspace{8pt}\subsection*{B.2 Calm Verbal De-Escalation Dos \& Don'ts}",
            r"\begin{itemize}[leftmargin=1.4em, itemsep=4pt]",
            r"\item \textbf{Do:} Speak slowly in a calm, non-judgmental tone and move to a quiet, safe room without locking the door.",
            r"\item \textbf{Do:} Ask simple grounding questions and confirm whether the student wants a trusted peer or nominated representative contacted.",
            r"\item \textbf{Do Not:} Lecture, threaten disciplinary action, apply physical restraint, film the scene, or leave an acutely distressed student alone.",
            r"\end{itemize}",
            r"\clearpage",
            "",
            r"\section*{Appendix C: Anonymized Incident Intake Worksheet}",
            r"\addcontentsline{toc}{section}{Appendix C: Anonymized Incident Intake Worksheet}",
            r"\noindent{\small\color{aegisMuted}Complete this non-diagnostic intake sheet during emergency dispatch and file inside the restricted Wellness Registry.}\par\vspace{8pt}",
            r"\noindent\begin{tabular}{@{}p{0.34\textwidth}p{0.60\textwidth}@{}}",
            r"\toprule",
            r"\textbf{Field} & \textbf{Recorded Entry (Non-Diagnostic)} \\",
            r"\midrule",
        ]
    )
    for field_name, placeholder in _INTAKE_WORKSHEET_ROWS:
        lines.append(rf"\textbf{{{escape_latex(field_name)}}} & {escape_latex(placeholder)} \\")
    lines.extend(
        [
            r"\bottomrule",
            r"\end{tabular}",
            r"\clearpage",
            "",
            r"\section*{Appendix D: Hospital Transfer \& Family Coordination Checklist}",
            r"\addcontentsline{toc}{section}{Appendix D: Hospital Transfer \& Family Coordination Checklist}",
            r"\noindent{\small\color{aegisMuted}Confirm every clinical, dignity, and confidentiality item prior to campus medical dispatch.}\par\vspace{6pt}",
            r"\begin{itemize}[leftmargin=1.4em, itemsep=6pt]",
        ]
    )
    for item in _TRANSFER_CHECKLIST:
        lines.append(rf"\item \fbox{{\rule{{0pt}}{{1.1ex}}\rule{{1.1ex}}{{0pt}}}} {escape_latex(item)}")
    lines.extend(
        [
            r"\end{itemize}",
            r"\clearpage",
            "",
            r"\section*{Appendix E: Return-to-Campus Reintegration \& Annual Review Log}",
            r"\addcontentsline{toc}{section}{Appendix E: Return-to-Campus Reintegration \& Annual Review Log}",
            r"\noindent{\small\color{aegisMuted}Use this non-punitive academic reintegration tracker and annual committee review log.}\par\vspace{8pt}",
            r"\noindent\begin{tabular}{@{}p{0.34\textwidth}p{0.60\textwidth}@{}}",
            r"\toprule",
            r"\textbf{Reintegration Control} & \textbf{Verification / Sign-Off} \\",
            r"\midrule",
        ]
    )
    for k_name, k_val in _REINTEGRATION_WORKSHEET_ROWS:
        lines.append(rf"\textbf{{{escape_latex(k_name)}}} & {escape_latex(k_val)} \\")
    lines.extend(
        [
            r"\bottomrule",
            r"\end{tabular}",
            r"\clearpage",
            "",
            r"\section*{Appendix F: Statutory \& Regulatory Compliance Matrix}",
            r"\addcontentsline{toc}{section}{Appendix F: Statutory \& Regulatory Compliance Matrix}",
            r"\noindent{\small\color{aegisMuted}Traceability mapping national legal mandates and clinical standards to SOP chapters.}\par\vspace{8pt}",
            r"\noindent\begin{tabular}{@{}p{0.28\textwidth}p{0.46\textwidth}p{0.20\textwidth}@{}}",
            r"\toprule",
            r"\textbf{Mandate / Standard} & \textbf{Key Requirement} & \textbf{SOP Chapters} \\",
            r"\midrule",
        ]
    )
    for mandate, req, ch_refs in _COMPLIANCE_MATRIX_ROWS:
        lines.append(
            rf"\textbf{{{escape_latex(mandate)}}} & {escape_latex(req)} & \texttt{{{escape_latex(ch_refs)}}} \\"
        )
    lines.extend([r"\bottomrule", r"\end{tabular}", ""])

    # Counsellor Sign-Off & Annual Audit Sheet (always present as final page)
    lines.extend(
        [
            r"\clearpage",
            r"\section*{Counsellor Sign-Off \& Attestation}",
            r"\addcontentsline{toc}{section}{Counsellor Sign-Off \& Attestation}",
        ]
    )
    if signoff:
        lines.extend(
            [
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
    else:
        lines.extend(
            [
                r"\noindent{\small This playbook remains a draft until reviewed and signed by a qualified campus counsellor or designated safety officer.}\par\vspace{10pt}",
                r"\noindent\begin{tabular}{@{}p{0.34\textwidth}p{0.62\textwidth}@{}}",
                r"\toprule",
                r"\textbf{Reviewing Counsellor Name} & \rule{6.5cm}{0.4pt} \\",
                r"\textbf{Role / Designation} & \rule{6.5cm}{0.4pt} \\",
                r"\textbf{Approval Decision} & \fbox{\rule{0pt}{1.1ex}\rule{1.1ex}{0pt}} Approved for Campus Rollout \quad \fbox{\rule{0pt}{1.1ex}\rule{1.1ex}{0pt}} Revisions Requested \\",
                r"\textbf{Signature \& Date} & \rule{6.5cm}{0.4pt} \\",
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
    static_dir: Path | None = None,
    kb_dir: Path | None = None,
    college_docs_dir: Path | None = None,
) -> None:
    """Render a classic Computer-Modern/serif LaTeX-styled PDF via PyMuPDF Story when pdflatex is unavailable."""
    chapter_list = _normalize_chapters_input(chapters)
    passed_count = sum(1 for c in chapter_list if c.get("status") == ChapterStatus.ACCEPTED_PASS.value)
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

    toc_items = "".join(
        f"<li><b>{html.escape(str(c.get('chapter_id', '')))}</b>: "
        f"{html.escape(str((c.get('draft') or {}).get('title') or c.get('chapter_id', '')))}</li>"
        for c in chapter_list
    )

    triage_rows_html = "".join(
        f"<tr><td><b>{html.escape(t)}</b></td><td>{html.escape(sla)}</td>"
        f"<td>{html.escape(trig)}</td><td>{html.escape(act)}</td></tr>"
        for t, sla, trig, act in _TRIAGE_MATRIX_ROWS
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
            steps = draft.get("steps") or []
            steps_html = ""
            role_rows_html = ""
            for step in steps:
                ev_raw = [str(e) for e in (step.get("evidence_ids") or [])]
                all_cited_ids.extend(ev_raw)
                ev_ids = ", ".join(ev_raw)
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
                sla_txt = f"{step['sla_minutes']} min" if step.get("sla_minutes") is not None else "Policy"
                contact_txt = str(step.get("contact") or ev_ids[:32])
                role_rows_html += (
                    f"<tr><td>{html.escape(str(step.get('order', '')))}</td>"
                    f"<td>{html.escape(str(step.get('owner') or ''))}</td>"
                    f"<td>{html.escape(sla_txt)}</td>"
                    f"<td><code>{html.escape(contact_txt)}</code></td></tr>"
                )

            role_tbl = (
                "<h3>Role Ownership &amp; SLA Summary</h3>"
                "<table class='booktabs'><tr><th>Step</th><th>Responsible Role</th><th>Target SLA</th><th>Contact / Source</th></tr>"
                f"{role_rows_html}</table>"
                if role_rows_html
                else ""
            )
            prohibited = draft.get("prohibited_actions") or []
            prohib_html = ""
            if prohibited:
                p_items = "".join(f"<li>{html.escape(str(p))}</li>" for p in prohibited)
                prohib_html = f"<div class='warnbox'><b>Prohibited Actions:</b><ul>{p_items}</ul></div>"

            rubric_html = ""
            if isinstance(rubric, dict):
                r_rows = ""
                for rk in _RUBRIC_KEYS:
                    ritem = rubric.get(rk)
                    if not isinstance(ritem, dict):
                        continue
                    r_val = f"{float(ritem.get('score') or 0):.1f}/{float(ritem.get('weight') or 0):.0f}"
                    r_rows += (
                        f"<tr><td>{html.escape(str(ritem.get('parameter') or rk))}</td>"
                        f"<td><code>{html.escape(r_val)}</code></td>"
                        f"<td>{html.escape(str(ritem.get('rationale') or ''))}</td></tr>"
                    )
                if r_rows:
                    rubric_html = (
                        "<h3>7-Parameter Safety &amp; Quality Audit Verification</h3>"
                        "<table class='booktabs'><tr><th>Rubric Criterion</th><th>Score</th><th>Verification Rationale</th></tr>"
                        f"{r_rows}</table>"
                    )

            sections_html.append(
                f"<div class='chapter-break'></div>"
                f"<h2>{idx}&nbsp;&nbsp;{html.escape(cid)}: {html.escape(ch_title)}</h2>"
                f"<p class='chmeta'><b>Classification:</b> {html.escape(source_kind)} &middot; "
                f"<b>Status:</b> {html.escape(status)} &middot; <b>Rubric Score:</b> {html.escape(score_str)}</p>"
                f"<p class='summary'><i>{html.escape(str(draft.get('summary') or ''))}</i></p>"
                f"<ol>{steps_html}</ol>{role_tbl}{prohib_html}{rubric_html}"
            )
        else:
            sections_html.append(
                f"<div class='chapter-break'></div>"
                f"<h2>{idx}&nbsp;&nbsp;{html.escape(cid)}</h2>"
                f"<p class='warnbox'>Status: {html.escape(status)} — No validated chapter draft available.</p>"
            )

    unique_cited = [c for c in dict.fromkeys(all_cited_ids) if c in evidence_lookup]
    appendix_a_html = ""
    if unique_cited:
        c_items = ""
        for cid_ref in unique_cited:
            chunk = evidence_lookup[cid_ref]
            snippet = chunk.text.strip()
            if len(snippet) > 1200:
                snippet = snippet[:1197].rstrip() + "..."
            c_items += (
                f"<li><b><code>{html.escape(cid_ref)}</code></b> "
                f"({html.escape(chunk.doc_id)}, Page {chunk.page_number}, {html.escape(chunk.section_ref)})<br/>"
                f"{html.escape(snippet)}</li>"
            )
        appendix_a_html = (
            "<div class='chapter-break'></div>"
            "<h2>Appendix A: Referenced Campus Rules &amp; Source Guidelines</h2>"
            f"<ul>{c_items}</ul>"
        )

    call_items = "".join(f"<li>{html.escape(s)}</li>" for s in _CALL_SCRIPT_STEPS)
    intake_rows = "".join(
        f"<tr><td><b>{html.escape(k)}</b></td><td>{html.escape(v)}</td></tr>"
        for k, v in _INTAKE_WORKSHEET_ROWS
    )
    transfer_items = "".join(f"<li>&#9744; {html.escape(t)}</li>" for t in _TRANSFER_CHECKLIST)
    reint_rows = "".join(
        f"<tr><td><b>{html.escape(k)}</b></td><td>{html.escape(v)}</td></tr>"
        for k, v in _REINTEGRATION_WORKSHEET_ROWS
    )
    comp_rows = "".join(
        f"<tr><td><b>{html.escape(m)}</b></td><td>{html.escape(req)}</td><td><code>{html.escape(chs)}</code></td></tr>"
        for m, req, chs in _COMPLIANCE_MATRIX_ROWS
    )
    role_cards_html = "".join(
        f"<h3>{html.escape(r_title)}</h3><ul>"
        + "".join(f"<li>{html.escape(b)}</li>" for b in bullets)
        + "</ul>"
        for r_title, bullets in _ROLE_PLAYCARDS
    )
    appendix_b_html = (
        "<div class='chapter-break'></div>"
        "<h2>Appendix B: Printable Field Call Script &amp; De-Escalation Guide</h2>"
        f"<h3>B.1 Mandatory 112 / Tele-MANAS Escalation Call Script</h3><ol>{call_items}</ol>"
        "<h3>B.2 Calm Verbal De-Escalation Dos &amp; Don'ts</h3><ul>"
        "<li><b>Do:</b> Speak calmly in a quiet space without locking doors.</li>"
        "<li><b>Do:</b> Contact a trusted peer or nominated representative with consent.</li>"
        "<li><b>Do Not:</b> Punish, restrain, film, or leave an acutely distressed student alone.</li></ul>"
        "<div class='chapter-break'></div>"
        "<h2>Appendix C: Anonymized Incident Intake Worksheet</h2>"
        f"<table class='booktabs'>{intake_rows}</table>"
        "<div class='chapter-break'></div>"
        "<h2>Appendix D: Hospital Transfer &amp; Family Coordination Checklist</h2>"
        f"<ul>{transfer_items}</ul>"
        "<div class='chapter-break'></div>"
        "<h2>Appendix E: Return-to-Campus Reintegration &amp; Annual Review Log</h2>"
        f"<table class='booktabs'>{reint_rows}</table>"
        "<div class='chapter-break'></div>"
        "<h2>Appendix F: Statutory &amp; Regulatory Compliance Matrix</h2>"
        "<table class='booktabs'><tr><th>Mandate / Standard</th><th>Key Requirement</th><th>SOP Chapters</th></tr>"
        f"{comp_rows}</table>"
    )

    if signoff:
        signoff_html = (
            "<div class='chapter-break'></div>"
            "<h2>Counsellor Sign-Off &amp; Attestation</h2>"
            "<table class='booktabs'>"
            f"<tr><td><b>Decision</b></td><td><b>{html.escape(str(signoff.get('decision', '')))}</b></td></tr>"
            f"<tr><td><b>Reviewer</b></td><td>{html.escape(str(signoff.get('reviewer_name', '')))} "
            f"({html.escape(str(signoff.get('reviewer_role', '')))})</td></tr>"
            f"<tr><td><b>Recorded At</b></td><td>{html.escape(str(signoff.get('recorded_at', '')))}</td></tr>"
            f"<tr><td><b>Notes</b></td><td>{html.escape(str(signoff.get('notes') or 'None'))}</td></tr>"
            "</table>"
        )
    else:
        signoff_html = (
            "<div class='chapter-break'></div>"
            "<h2>Counsellor Sign-Off &amp; Attestation</h2>"
            "<p>This playbook remains a draft until reviewed and signed by a qualified campus counsellor or safety officer.</p>"
            "<table class='booktabs'>"
            "<tr><td><b>Reviewing Counsellor Name</b></td><td>______________________________</td></tr>"
            "<tr><td><b>Role / Designation</b></td><td>______________________________</td></tr>"
            "<tr><td><b>Approval Decision</b></td><td>&#9744; Approved &nbsp;&nbsp; &#9744; Revisions Requested</td></tr>"
            "<tr><td><b>Signature &amp; Date</b></td><td>______________________________</td></tr>"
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
        table.booktabs {{ width: 100%; border-collapse: collapse; border-top: 1.2pt solid #0f172a; border-bottom: 1.2pt solid #0f172a; margin: 6pt 0 10pt 0; font-size: 9.5pt; }}
        table.booktabs th {{ text-align: left; padding: 4pt 6pt; border-bottom: 0.8pt solid #0f172a; }}
        table.booktabs td {{ padding: 4pt 6pt; vertical-align: top; border-bottom: 0.3pt solid #e2e8f0; }}
        .notice {{ border: 0.8pt solid #1d4ed8; background-color: #f8fafc; padding: 7pt 9pt; font-size: 9.2pt; margin: 8pt 0 12pt 0; }}
        h2 {{ font-size: 13pt; color: #0f172a; border-bottom: 0.7pt solid #1d4ed8; padding-bottom: 2pt; margin-top: 10pt; }}
        h3 {{ font-size: 11pt; color: #0f172a; margin-top: 10pt; margin-bottom: 4pt; }}
        .chmeta {{ font-size: 9pt; color: #475569; margin: 2pt 0 5pt 0; }}
        .summary {{ margin: 4pt 0 6pt 0; }}
        ol {{ padding-left: 18pt; }}
        ol li {{ margin-bottom: 6pt; }}
        .meta {{ font-size: 9pt; color: #0f766e; }}
        .cit {{ font-size: 8.5pt; color: #475569; font-family: "Courier New", monospace; }}
        .warnbox {{ border: 0.8pt solid #dc2626; background-color: #fef2f2; padding: 6pt 8pt; font-size: 9.2pt; margin: 6pt 0; }}
        .warnbox ul {{ margin: 3pt 0 0 0; padding-left: 16pt; }}
        .chapter-break {{ page-break-before: always; }}
    </style>
    </head>
    <body>
        <div class="center">
            <div class="eyebrow">AegisCampus &middot; Campus Mental Wellness Governance</div>
            <h1>Campus Mental Wellness Crisis Response Playbook</h1>
            <div class="sub">Operational Handbook &middot; Playbook ID: {html.escape(run_id)}</div>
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
        <div class="chapter-break"></div>
        <h2>Table of Contents</h2>
        <ul>{toc_items}</ul>
        <div class="chapter-break"></div>
        <h2>Quick-Reference Emergency Action Card</h2>
        <p><b>Mandatory Sequence:</b> Assess Risk &rarr; Stabilize &amp; Never Leave Alone &rarr; Call <b>112</b> &rarr; Bridge to Counsellor / Tele-MANAS (<b>14416</b>) &rarr; Notify Duty Warden.</p>
        <table class="booktabs">
            <tr><th>Severity Tier</th><th>Max SLA</th><th>Observable Triggers</th><th>Immediate Action</th></tr>
            {triage_rows_html}
        </table>
        <div class="chapter-break"></div>
        <h2>Role-Based Campus Action Playcards</h2>
        {role_cards_html}
        {''.join(sections_html)}
        {appendix_a_html}
        {appendix_b_html}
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
            static_dir=static_dir,
            kb_dir=kb_dir,
            college_docs_dir=college_docs_dir,
        )
        engine = "pymupdf-latex-fallback"
    return tex_path, pdf_path, engine
