"""PRD v2.0 Operator Control Panel (Button-and-Tab Streamlit UI, no chatbot)."""

from __future__ import annotations

import html
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pymupdf
import streamlit as st
from dotenv import load_dotenv

from sop_pipeline.models import CHAPTER_SPECS, ChapterStatus, EvidenceChunk
from sop_pipeline.rag import ALLOWED_BYOD_EXTENSIONS, ingest_college_docs_dir, load_corpus_chunks
from sop_pipeline.utils import EventLogger, write_json_atomic
from sop_pipeline.utils.latex_pdf import generate_playbook_latex_and_pdf

PROJECT_ROOT = Path(__file__).resolve().parents[1]
OUTPUTS_DIR = PROJECT_ROOT / "outputs"
INPUTS_DIR = PROJECT_ROOT / "inputs"
KB_DIR = PROJECT_ROOT / "knowledge_base"

RUN_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
STATIC_CHAPTER_IDS = {"CH-01", "CH-02", "CH-05"}

SAFETY_BANNER_TEXT = (
    "Draft for human review. Sanitized/synthetic data only. "
    "Not for use in a real emergency (Call 112 or Tele-MANAS 14416)."
)

MOCK_SCENARIOS = [
    "ok",
    "placeholder",
    "truncated_once",
    "unsupported_claim",
    "ch03_contradiction",
    "timeout_ch04",
    "audit_fail",
    "audit_fail_once",
    "contradiction_once",
    "section3_scenario",
]

MOCK_SCENARIO_LABELS: dict[str, str] = {
    "ok": "Normal Run (All Safety Checks Pass)",
    "placeholder": "Test: Blank or Incomplete Draft ('TBD')",
    "truncated_once": "Test: Cut-Off AI Reply (Auto-Recovers)",
    "unsupported_claim": "Test: Claim Without a Verified Source",
    "ch03_contradiction": "Test: Conflicting Emergency Steps (Blocks)",
    "timeout_ch04": "Test: Slow AI Timeout on One Chapter",
    "audit_fail": "Test: Fails Safety Score Threshold (Blocks)",
    "audit_fail_once": "Test: Fails First Audit, Auto-Fixes on Retry",
    "contradiction_once": "Test: Conflict Caught & Auto-Fixed",
    "section3_scenario": "Test: Multi-Error Stress Test",
}

ERROR_DESCRIPTIONS: dict[str, str] = {
    "PLACEHOLDER": "placeholder text left in a field (e.g. TBD or TODO)",
    "GATE_SCHEMA_OR_PLACEHOLDER": "invalid schema or placeholder text left in a field",
    "SCHEMA": "output did not match the required chapter JSON structure",
    "WRONG_CHAPTER": "generated chapter ID did not match the requested chapter",
    "UNSUPPORTED_CLAIM": "citation ID not found in retrieved evidence",
    "GATE_UNSUPPORTED_CLAIM": "claim unsupported by cited evidence",
    "GATE_SAFETY_VIOLATION": "unsafe, coercive, or repealed-statute wording detected",
    "GATE_STATIC_INTEGRITY": "static canonical checksum or version mismatch",
    "GATE_CROSS_CHAPTER_CONTRADICTION": "contradicts another chapter's sequence, SLA, or contacts",
    "GATE_INCOMPLETE_COVERAGE": "chapter missing, not generated, or skipped due to upstream failure",
    "PROVIDER_TIMEOUT": "model request timed out before completing",
    "TRUNCATED": "model response was cut off before finishing JSON",
    "INSUFFICIENT_EVIDENCE": "not enough relevant evidence found; pipeline abstained",
    "SOURCE_CONFLICT": "conflicting active sources at the same authority tier",
    "AUDITOR_FAILED": "AI auditor failed or timed out; chapter marked unaudited",
}


def validate_run_name(run_name: str) -> str:
    """Validate run ID against ^[A-Za-z0-9_-]{1,40}$."""
    cleaned = (run_name or "").strip()
    if not RUN_NAME_RE.fullmatch(cleaned):
        raise ValueError("Run name must be 1-40 chars of letters, numbers, hyphens, and underscores.")
    return cleaned


def plain_english_error(code: str) -> str:
    """Convert backend error/gate codes into plain-English descriptions."""
    if code in ERROR_DESCRIPTIONS:
        return ERROR_DESCRIPTIONS[code]
    if code.startswith("SKIPPED_UPSTREAM_FAILED:"):
        deps = code.split(":", 1)[1]
        return f"skipped because upstream chapter(s) failed ({deps})"
    if code.startswith("AUDITOR_FAILED:"):
        return ERROR_DESCRIPTIONS["AUDITOR_FAILED"]
    return code


def format_chapter_errors(ch_data: dict[str, Any]) -> str:
    """Collect plain-English errors, gates, and audit findings for a chapter dict."""
    items: list[str] = []
    for err in ch_data.get("errors") or []:
        msg = plain_english_error(str(err))
        if msg not in items:
            items.append(msg)

    audit = ch_data.get("audit")
    if isinstance(audit, dict):
        for gate in audit.get("hard_fail_gates") or []:
            msg = plain_english_error(str(gate))
            if msg not in items:
                items.append(msg)
        for finding in audit.get("findings") or []:
            text = str(finding).strip()
            if text and text not in items:
                items.append(text)

    return "; ".join(items) if items else "None"


def list_runs(outputs_dir: Path = OUTPUTS_DIR) -> list[str]:
    """List previous run directories in outputs/ sorted newest-modified first."""
    if not outputs_dir.exists() or not outputs_dir.is_dir():
        return []
    candidates: list[tuple[float, str]] = []
    for entry in outputs_dir.iterdir():
        if not entry.is_dir() or not RUN_NAME_RE.fullmatch(entry.name):
            continue
        if (entry / "run_manifest.json").exists() or any(entry.glob("CH-*.json")):
            try:
                mtime = entry.stat().st_mtime
            except OSError:
                mtime = 0.0
            candidates.append((mtime, entry.name))
    candidates.sort(key=lambda item: (-item[0], item[1]))
    return [name for _, name in candidates]


def safe_read_json(path: Path) -> dict[str, Any] | None:
    """Safely read a JSON object without crashing on missing or corrupt files."""
    if not path.exists() or not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return None


def safe_read_events(run_dir: Path) -> list[dict[str, Any]]:
    """Safely parse run_events.jsonl lines."""
    events_path = run_dir / "run_events.jsonl"
    if not events_path.exists():
        return []
    records: list[dict[str, Any]] = []
    try:
        for line in events_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
                if isinstance(obj, dict):
                    records.append(obj)
            except json.JSONDecodeError:
                continue
    except OSError:
        return []
    return records


def save_uploaded_college_docs(
    uploaded_files: list[Any],
    run_name: str,
    inputs_dir: Path = INPUTS_DIR,
) -> Path | None:
    """Save Streamlit UploadedFile objects safely into inputs/<run_id>/."""
    if not uploaded_files:
        return None
    safe_run = validate_run_name(run_name)
    target_dir = inputs_dir / safe_run
    target_dir.mkdir(parents=True, exist_ok=True)
    for uf in uploaded_files:
        raw_name = Path(getattr(uf, "name", "upload.txt")).name
        safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", raw_name)
        ext = Path(safe_name).suffix.lower()
        if ext not in ALLOWED_BYOD_EXTENSIONS:
            raise ValueError(f"Unsupported upload file extension: {raw_name}")
        data = uf.getvalue() if hasattr(uf, "getvalue") else uf.read()
        (target_dir / safe_name).write_bytes(data)
    return target_dir


def run_cli_action(
    *,
    action: str,
    provider: str,
    run_name: str,
    fault_scenario: str | None = None,
    college_docs_dir: Path | None = None,
    repair_chapters: str | None = None,
    outputs_dir: Path = OUTPUTS_DIR,
) -> tuple[int, str, str]:
    """Invoke `python -m sop_pipeline <action> ...` with safe argument list (never shell=True)."""
    safe_run = validate_run_name(run_name)
    if action not in {"run", "resume", "repair"}:
        raise ValueError(f"Unsupported CLI action: {action}")
    if provider not in {"mock", "groq", "gemini", "openai"}:
        raise ValueError(f"Unsupported provider: {provider}")

    cmd: list[str] = [
        sys.executable,
        "-m",
        "sop_pipeline",
        action,
        "--provider",
        provider,
        "--run-id",
        safe_run,
        "--out",
        str(outputs_dir),
    ]
    if action == "repair":
        if not repair_chapters:
            raise ValueError("Select at least one chapter to repair.")
        cmd.extend(["--chapters", repair_chapters])
    if college_docs_dir is not None and college_docs_dir.exists():
        cmd.extend(["--college-docs", str(college_docs_dir)])
    if provider == "mock" and fault_scenario and fault_scenario != "ok":
        cmd.extend(["--fault-scenario", fault_scenario])

    proc = subprocess.run(
        cmd,
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
        shell=False,
        timeout=600,
    )
    return proc.returncode, proc.stdout or "", proc.stderr or ""


def build_scorecard_table(manifest: dict[str, Any] | None, run_dir: Path) -> list[dict[str, Any]]:
    """Build the 8-row Chapter Matrix for Tab 1."""
    chapters_map = (manifest or {}).get("chapters") or {}
    rows: list[dict[str, Any]] = []
    for spec in CHAPTER_SPECS:
        cid = spec.id
        ch_data = chapters_map.get(cid) or safe_read_json(run_dir / f"{cid}.json")
        if not isinstance(ch_data, dict):
            rows.append(
                {
                    "Chapter": cid,
                    "Topic": spec.title,
                    "Status": "MISSING",
                    "Score": "NOT_SCORED",
                    "Hard-Fail Gates": "GATE_INCOMPLETE_COVERAGE",
                    "Issues (Plain English)": "chapter file missing from run artifacts",
                }
            )
            continue

        audit = ch_data.get("audit")
        score_val: Any = "NOT_SCORED"
        gates: list[str] = []
        if isinstance(audit, dict):
            gates = [str(g) for g in audit.get("hard_fail_gates") or []]
            rubric = audit.get("rubric")
            if audit.get("scored") and isinstance(rubric, dict) and rubric.get("total_score") is not None:
                score_val = f"{float(rubric['total_score']):.1f}"

        rows.append(
            {
                "Chapter": cid,
                "Topic": spec.title,
                "Status": str(ch_data.get("status") or "UNKNOWN"),
                "Score": score_val,
                "Hard-Fail Gates": ", ".join(gates) if gates else "None",
                "Issues (Plain English)": format_chapter_errors(ch_data),
            }
        )
    return rows


def resolve_citation_passages(
    run_name: str,
    inputs_dir: Path = INPUTS_DIR,
    kb_dir: Path = KB_DIR,
) -> dict[str, EvidenceChunk]:
    """Load chunk lookup index across permanent knowledge_base and run-scoped BYOD docs."""
    by_id: dict[str, EvidenceChunk] = {}
    if kb_dir.exists():
        for chunk in load_corpus_chunks(kb_dir):
            by_id[chunk.chunk_id] = chunk
    byod_dir = inputs_dir / run_name
    if byod_dir.exists() and byod_dir.is_dir():
        try:
            byod_chunks, _ = ingest_college_docs_dir(byod_dir)
            for chunk in byod_chunks:
                by_id[chunk.chunk_id] = chunk
        except Exception:
            pass
    return by_id


def record_human_signoff(
    *,
    run_dir: Path,
    reviewer_name: str,
    reviewer_role: str,
    decision: str,
    notes: str,
    checklist_confirmed: bool,
) -> dict[str, Any]:
    """Record mandatory human counselor sign-off ONLY when gate status is PUBLISHABLE."""
    manifest = safe_read_json(run_dir / "run_manifest.json")
    if manifest is None:
        raise ValueError("Run manifest not found; run the pipeline first.")
    if manifest.get("overall_status") != "PUBLISHABLE":
        raise ValueError("Cannot record human sign-off on a BLOCKED or incomplete run.")
    if not reviewer_name.strip() or not reviewer_role.strip():
        raise ValueError("Reviewer name and role are required.")
    if not checklist_confirmed:
        raise ValueError("All review checklist confirmations must be checked.")
    if decision not in {"APPROVED", "CHANGES_REQUESTED"}:
        raise ValueError(f"Invalid sign-off decision: {decision}")

    payload = {
        "run_id": manifest.get("run_id", run_dir.name),
        "reviewer_name": reviewer_name.strip(),
        "reviewer_role": reviewer_role.strip(),
        "decision": decision,
        "notes": notes.strip(),
        "checklist_confirmed": True,
        "recorded_at": datetime.now(timezone.utc).isoformat(),
    }
    write_json_atomic(run_dir / "human_signoff.json", payload)
    EventLogger(run_dir / "run_events.jsonl").log(
        "HUMAN_SIGNOFF_RECORDED",
        reviewer=payload["reviewer_name"],
        role=payload["reviewer_role"],
        decision=decision,
    )
    if decision == "APPROVED":
        manifest["human_approved_by"] = f"{payload['reviewer_name']} ({payload['reviewer_role']})"
        write_json_atomic(run_dir / "run_manifest.json", manifest)
    try:
        run_id_val = str(manifest.get("run_id", run_dir.name))
        byod_candidate = INPUTS_DIR / run_id_val
        generate_playbook_latex_and_pdf(
            run_dir=run_dir,
            run_id=run_id_val,
            chapters=manifest.get("chapters") or {},
            aggregate_score=manifest.get("diagnostic_only_mean"),
            min_chapter_score=manifest.get("min_chapter_score"),
            overall_status=str(manifest.get("overall_status") or "PUBLISHABLE"),
            provider=str(manifest.get("provider") or "mock"),
            signoff=payload,
            static_dir=PROJECT_ROOT / "static_canonical",
            kb_dir=KB_DIR,
            college_docs_dir=byod_candidate if byod_candidate.exists() else None,
        )
    except Exception:
        pass
    return payload


def _inject_modern_styles() -> None:
    """Apply rich, high-contrast AegisCampus visual system (deep-slate sidebar + gradient hero + elevated cards)."""
    st.markdown(
        """
        <style>
        /* Soft tinted canvas so white cards pop cleanly */
        .stApp {
            background-color: #f3f6fc;
            color: #0f172a;
        }
        header[data-testid="stHeader"] {
            background-color: rgba(243, 246, 252, 0.85);
            backdrop-filter: blur(8px);
        }
        [data-testid="stMainBlockContainer"],
        .block-container {
            padding-top: 3.75rem !important;
            padding-bottom: 3rem;
            max-width: 1140px;
        }

        /* Rich Deep-Slate Sidebar */
        section[data-testid="stSidebar"] {
            background: linear-gradient(180deg, #0f172a 0%, #162033 100%);
            border-right: 1px solid #1e293b;
        }
        section[data-testid="stSidebar"] * {
            color: #f1f5f9;
        }
        section[data-testid="stSidebar"] h1,
        section[data-testid="stSidebar"] h2,
        section[data-testid="stSidebar"] h3 {
            color: #ffffff !important;
        }
        section[data-testid="stSidebar"] [data-testid="stCaptionContainer"] p {
            color: #cbd5e1 !important;
            font-size: 0.8rem !important;
        }
        section[data-testid="stSidebar"] [data-testid="stSidebarUserContent"] {
            padding-top: 1rem;
        }
        section[data-testid="stSidebar"] .stButton > button {
            border-radius: 12px;
            border: 1px solid transparent;
            text-align: left;
            justify-content: flex-start;
            font-weight: 500;
            font-size: 0.87rem;
            padding: 0.5rem 0.9rem;
            transition: all 0.15s ease;
        }
        section[data-testid="stSidebar"] .stButton > button[kind="secondary"] {
            background-color: rgba(255, 255, 255, 0.05);
            color: #e2e8f0;
            border-color: rgba(255, 255, 255, 0.08);
        }
        section[data-testid="stSidebar"] .stButton > button[kind="secondary"]:hover {
            background-color: rgba(59, 130, 246, 0.18);
            border-color: rgba(96, 165, 250, 0.45);
            color: #ffffff;
        }
        section[data-testid="stSidebar"] .stButton > button[kind="primary"] {
            background: linear-gradient(135deg, #2563eb 0%, #0d9488 100%);
            color: #ffffff;
            border: none;
            font-weight: 600;
            box-shadow: 0 4px 12px rgba(37, 99, 235, 0.35);
        }
        section[data-testid="stSidebar"] hr {
            border-color: rgba(148, 163, 184, 0.2);
        }
        section[data-testid="stSidebar"] [data-testid="stExpander"] {
            background-color: rgba(255, 255, 255, 0.04);
            border: 1px solid rgba(148, 163, 184, 0.2);
            border-radius: 12px;
        }

        /* Vibrant Gradient Hero Card */
        .aegis-hero {
            background: linear-gradient(135deg, #0f172a 0%, #1d4ed8 55%, #0d9488 100%);
            border-radius: 22px;
            padding: 1.5rem 1.75rem;
            color: #ffffff;
            box-shadow: 0 10px 28px rgba(29, 78, 216, 0.18);
            margin-bottom: 1rem;
        }
        .aegis-hero-top {
            display: flex;
            align-items: flex-start;
            justify-content: space-between;
            gap: 1rem;
            flex-wrap: wrap;
        }
        .aegis-eyebrow {
            display: inline-block;
            font-size: 0.72rem;
            font-weight: 700;
            letter-spacing: 0.08em;
            text-transform: uppercase;
            color: #99f6e4;
            margin-bottom: 0.35rem;
        }
        .aegis-hero-title {
            font-size: 1.8rem;
            font-weight: 700;
            letter-spacing: -0.025em;
            color: #ffffff;
            margin: 0;
            line-height: 1.2;
        }
        .aegis-hero-sub {
            font-size: 0.94rem;
            color: #e2e8f0;
            margin: 0.4rem 0 0 0;
            max-width: 720px;
            line-height: 1.45;
        }
        .aegis-hero-badges {
            display: flex;
            flex-wrap: wrap;
            gap: 0.5rem;
            margin-top: 1rem;
        }
        .aegis-glass-badge {
            background: rgba(255, 255, 255, 0.14);
            border: 1px solid rgba(255, 255, 255, 0.22);
            backdrop-filter: blur(6px);
            border-radius: 999px;
            padding: 0.28rem 0.78rem;
            font-size: 0.78rem;
            font-weight: 600;
            color: #ffffff;
        }
        .sop-pill {
            display: inline-flex;
            align-items: center;
            gap: 0.35rem;
            padding: 0.38rem 0.9rem;
            border-radius: 999px;
            font-size: 0.8rem;
            font-weight: 700;
            white-space: nowrap;
        }
        .sop-pill-success {
            background-color: #dcfce7;
            color: #14532d;
            border: 1px solid #86efac;
        }
        .sop-pill-danger {
            background-color: #fee2e2;
            color: #7f1d1d;
            border: 1px solid #fca5a5;
        }
        .sop-pill-warn {
            background-color: #fef3c7;
            color: #78350f;
            border: 1px solid #fcd34d;
        }
        .sop-pill-neutral {
            background: rgba(255, 255, 255, 0.18);
            color: #ffffff;
            border: 1px solid rgba(255, 255, 255, 0.3);
        }

        /* Elevated White Launcher Card */
        .st-key-launcher_card {
            border-radius: 20px !important;
            border: 1px solid #dbeafe !important;
            background-color: #ffffff !important;
            box-shadow: 0 8px 24px rgba(15, 23, 42, 0.06);
            padding: 0.5rem 0.75rem;
        }

        /* Pill buttons & colorful tabs */
        [data-testid="stMain"] .stButton > button,
        [data-testid="stMain"] .stPopover > button,
        [data-testid="stMain"] .stDownloadButton > button {
            border-radius: 999px;
            font-weight: 600;
        }
        [data-testid="stMain"] .stButton > button[kind="primary"] {
            background: linear-gradient(135deg, #2563eb 0%, #0d9488 100%);
            border: none;
            box-shadow: 0 4px 12px rgba(37, 99, 235, 0.25);
        }
        button[data-baseweb="tab"] {
            font-weight: 600;
            font-size: 0.9rem;
            padding: 0.6rem 1rem;
        }

        /* Elevated Metric Cards with uniform height & crisp non-truncating values */
        div[data-testid="stMetric"] {
            background-color: #ffffff;
            border: 1px solid #e2e8f0;
            border-top: 3px solid #2563eb;
            border-radius: 14px;
            padding: 0.9rem 1rem;
            min-height: 116px;
            display: flex;
            flex-direction: column;
            justify-content: center;
            box-shadow: 0 2px 10px rgba(15, 23, 42, 0.04);
        }
        div[data-testid="stMetric"] [data-testid="stMetricValue"] {
            font-size: 1.55rem !important;
            line-height: 1.25 !important;
        }

        /* SOP Step Cards & Guards */
        .sop-step-card {
            background-color: #ffffff;
            border: 1px solid #e2e8f0;
            border-left: 4px solid #2563eb;
            border-radius: 14px;
            padding: 0.95rem 1.1rem;
            margin-bottom: 0.75rem;
            box-shadow: 0 2px 8px rgba(15, 23, 42, 0.03);
        }
        .sop-step-head {
            display: flex;
            align-items: center;
            justify-content: space-between;
            gap: 0.5rem;
            flex-wrap: wrap;
            margin-bottom: 0.4rem;
        }
        .sop-step-owner {
            font-weight: 700;
            font-size: 0.95rem;
            color: #0f172a;
        }
        .sop-step-meta {
            display: inline-flex;
            gap: 0.4rem;
            flex-wrap: wrap;
        }
        .sop-chip {
            display: inline-block;
            background-color: #dbeafe;
            color: #1e40af;
            border: 1px solid #bfdbfe;
            border-radius: 999px;
            padding: 0.14rem 0.6rem;
            font-size: 0.74rem;
            font-weight: 600;
        }
        .sop-chip-muted {
            background-color: #ccfbf1;
            color: #115e59;
            border-color: #99f6e4;
        }
        .sop-step-body {
            font-size: 0.92rem;
            color: #1e293b;
            line-height: 1.52;
            margin-bottom: 0.45rem;
        }
        .sop-step-cits {
            font-size: 0.76rem;
            color: #64748b;
            font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
        }
        .sop-prohibited-box {
            background-color: #fef2f2;
            border: 1px solid #fecaca;
            border-left: 4px solid #dc2626;
            border-radius: 14px;
            padding: 0.9rem 1.05rem;
            margin-top: 0.75rem;
        }
        .sop-prohibited-title {
            color: #991b1b;
            font-weight: 700;
            font-size: 0.86rem;
            margin-bottom: 0.35rem;
        }
        .sop-rubric-row {
            background-color: #ffffff;
            border: 1px solid #e2e8f0;
            border-radius: 12px;
            padding: 0.65rem 0.85rem;
            margin-bottom: 0.55rem;
        }
        .sop-rubric-head {
            display: flex;
            justify-content: space-between;
            font-size: 0.84rem;
            font-weight: 600;
            color: #1e293b;
            margin-bottom: 0.25rem;
        }
        .sop-rubric-bar-bg {
            background-color: #e2e8f0;
            border-radius: 999px;
            height: 7px;
            overflow: hidden;
        }
        .sop-rubric-bar-fill {
            height: 100%;
            border-radius: 999px;
            background-color: #2563eb;
        }
        .sop-rubric-rationale {
            font-size: 0.78rem;
            color: #64748b;
            margin-top: 0.2rem;
        }
        .sop-stepper {
            display: grid;
            grid-template-columns: repeat(4, minmax(0, 1fr));
            gap: 0.6rem;
            margin-bottom: 0.85rem;
        }
        @media (max-width: 780px) {
            .sop-stepper {
                grid-template-columns: repeat(2, minmax(0, 1fr));
            }
        }
        .sop-step-pill {
            border-radius: 14px;
            padding: 0.65rem 0.85rem;
            border: 1px solid #e2e8f0;
            background-color: #ffffff;
            box-shadow: 0 2px 6px rgba(15, 23, 42, 0.03);
        }
        .sop-step-pill-done {
            background-color: #ecfdf5;
            border-color: #6ee7b7;
        }
        .sop-step-pill-active {
            background-color: #eff6ff;
            border-color: #60a5fa;
            box-shadow: 0 4px 12px rgba(37, 99, 235, 0.12);
        }
        .sop-step-pill-blocked {
            background-color: #fef2f2;
            border-color: #fca5a5;
        }
        .sop-step-num {
            font-size: 0.72rem;
            font-weight: 700;
            text-transform: uppercase;
            letter-spacing: 0.04em;
            color: #2563eb;
        }
        .sop-step-pill-done .sop-step-num { color: #059669; }
        .sop-step-pill-blocked .sop-step-num { color: #dc2626; }
        .sop-step-name {
            font-size: 0.88rem;
            font-weight: 700;
            color: #0f172a;
            margin-top: 0.1rem;
        }
        .sop-step-desc {
            font-size: 0.75rem;
            color: #64748b;
            margin-top: 0.1rem;
        }
        .aegis-logo-wrap {
            display: flex;
            align-items: center;
            gap: 0.6rem;
            padding: 0.25rem 0.15rem 0.45rem 0.15rem;
        }
        .aegis-logo-mark {
            width: 30px;
            height: 30px;
            border-radius: 9px;
            background: linear-gradient(135deg, #38bdf8 0%, #2563eb 55%, #14b8a6 100%);
            display: inline-flex;
            align-items: center;
            justify-content: center;
            box-shadow: 0 4px 12px rgba(56, 189, 248, 0.35);
            flex-shrink: 0;
        }
        .aegis-logo-text {
            font-size: 0.92rem;
            font-weight: 700;
            letter-spacing: 0.05em;
            text-transform: uppercase;
            background: linear-gradient(90deg, #ffffff 0%, #bae6fd 65%, #99f6e4 100%);
            -webkit-background-clip: text;
            -webkit-text-fill-color: transparent;
            line-height: 1.1;
        }
        .aegis-logo-sub {
            font-size: 0.72rem;
            color: #cbd5e1;
            margin-top: 0.12rem;
        }
        .aegis-bento-grid {
            display: grid;
            grid-template-columns: repeat(4, minmax(0, 1fr));
            gap: 0.7rem;
            margin-bottom: 1rem;
        }
        @media (max-width: 860px) {
            .aegis-bento-grid {
                grid-template-columns: repeat(2, minmax(0, 1fr));
            }
        }
        .aegis-bento-card {
            background: #ffffff;
            border: 1px solid #e2e8f0;
            border-radius: 16px;
            padding: 0.85rem 0.95rem;
            box-shadow: 0 4px 14px rgba(15, 23, 42, 0.04);
            transition: transform 0.15s ease, box-shadow 0.15s ease;
        }
        .aegis-bento-blue { border-top: 3px solid #2563eb; }
        .aegis-bento-teal { border-top: 3px solid #0d9488; }
        .aegis-bento-indigo { border-top: 3px solid #4f46e5; }
        .aegis-bento-emerald { border-top: 3px solid #059669; }
        .aegis-bento-icon {
            display: inline-flex;
            align-items: center;
            justify-content: center;
            width: 28px;
            height: 28px;
            border-radius: 8px;
            font-size: 0.9rem;
            margin-bottom: 0.45rem;
        }
        .aegis-bento-blue .aegis-bento-icon { background: #dbeafe; color: #1d4ed8; }
        .aegis-bento-teal .aegis-bento-icon { background: #ccfbf1; color: #0f766e; }
        .aegis-bento-indigo .aegis-bento-icon { background: #e0e7ff; color: #4338ca; }
        .aegis-bento-emerald .aegis-bento-icon { background: #d1fae5; color: #047857; }
        .aegis-bento-title {
            font-size: 0.87rem;
            font-weight: 700;
            color: #0f172a;
            margin-bottom: 0.2rem;
        }
        .aegis-bento-desc {
            font-size: 0.77rem;
            color: #64748b;
            line-height: 1.4;
        }
        .aegis-footer-note {
            margin-top: 2rem;
            padding-top: 0.85rem;
            border-top: 1px solid #e2e8f0;
            font-size: 0.78rem;
            color: #64748b;
            text-align: center;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def _display_playbook_name(run_name: str) -> str:
    """Map internal verification IDs to friendly titles while keeping user names verbatim."""
    friendly = {
        "verify_full": "Passing Example (All Checks OK)",
        "verify_fault": "Auto-Repaired Example (Recovered)",
    }
    return friendly.get(run_name, run_name)


def _get_run_sidebar_label(run_name: str) -> str:
    """Build a clean sidebar label for a saved playbook."""
    label = _display_playbook_name(run_name)
    manifest = safe_read_json(OUTPUTS_DIR / run_name / "run_manifest.json")
    if not manifest:
        return label
    overall = str(manifest.get("overall_status") or "")
    if overall == "PUBLISHABLE":
        if manifest.get("human_approved_by"):
            return f"✓  {label}"
        return f"●  {label}"
    if overall in {"BLOCKED", "STATIC_ERROR"}:
        return f"!  {label}"
    return f"○  {label}"


def _execute_pipeline_action(
    *,
    action: str,
    run_name_input: str,
    provider: str,
    fault_scenario: str | None,
    uploaded_files: list[Any],
    repair_chapters: str | None = None,
) -> None:
    """Validate inputs, persist BYOD uploads, execute CLI action, and refresh state."""
    try:
        safe_run = validate_run_name(run_name_input)
        college_dir = save_uploaded_college_docs(uploaded_files or [], safe_run)
        if college_dir is None and (INPUTS_DIR / safe_run).exists():
            college_dir = INPUTS_DIR / safe_run
        with st.spinner(f"Executing `{action}` on `{safe_run}`..."):
            code, stdout, stderr = run_cli_action(
                action=action,
                provider=provider,
                run_name=safe_run,
                fault_scenario=fault_scenario,
                college_docs_dir=college_dir,
                repair_chapters=repair_chapters,
            )
        st.session_state["selected_run"] = safe_run
        st.session_state["last_cli_feedback"] = (code, stdout, stderr)
        st.rerun()
    except Exception as exc:
        st.error(str(exc))


def _render_sidebar(active_run: str | None) -> None:
    """Render sleek dark-slate sidebar separating user playbooks from example runs."""
    with st.sidebar:
        st.markdown(
            """
            <div class="aegis-logo-wrap">
                <div class="aegis-logo-mark">
                    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#ffffff" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round">
                        <path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/>
                        <path d="M9 12l2 2 4-4"/>
                    </svg>
                </div>
                <div>
                    <div class="aegis-logo-text">AegisCampus</div>
                    <div class="aegis-logo-sub">Campus Safety Governance</div>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

        if st.button(
            "＋  Create New Playbook",
            key="new_run_btn",
            type="primary" if active_run is None else "secondary",
            width="stretch",
        ):
            existing = set(list_runs())
            idx = 1
            while f"campus_playbook_{idx}" in existing:
                idx += 1
            st.session_state["selected_run"] = None
            st.session_state["run_name_input"] = f"campus_playbook_{idx}"
            st.session_state["last_cli_feedback"] = None
            st.rerun()

        st.divider()
        runs = list_runs()
        user_runs = [r for r in runs if not r.startswith("verify_")]
        demo_runs = [r for r in runs if r.startswith("verify_")]

        st.caption("YOUR PLAYBOOKS")
        if not user_runs:
            st.caption("No custom playbooks yet. Build one on the right or try an example below.")
        else:
            for r in user_runs[:12]:
                btn_type = "primary" if r == active_run else "secondary"
                if st.button(_get_run_sidebar_label(r), key=f"select_run_{r}", type=btn_type, width="stretch"):
                    st.session_state["selected_run"] = r
                    st.session_state["run_name_input"] = r
                    st.session_state["last_cli_feedback"] = None
                    st.rerun()

        if demo_runs:
            with st.expander("Example Playbooks", expanded=False):
                for r in demo_runs:
                    btn_type = "primary" if r == active_run else "secondary"
                    if st.button(_get_run_sidebar_label(r), key=f"select_run_{r}", type=btn_type, width="stretch"):
                        st.session_state["selected_run"] = r
                        st.session_state["run_name_input"] = r
                        st.session_state["last_cli_feedback"] = None
                        st.rerun()

        st.divider()
        st.caption("24x7 Helplines: 112 · Tele-MANAS 14416")


def _render_workflow_stepper(manifest: dict[str, Any] | None, selected_run: str | None) -> None:
    """Render a clean 4-stage visual workflow bar."""
    if not selected_run or manifest is None:
        states = ["active", "pending", "pending", "pending"]
    else:
        overall = str(manifest.get("overall_status") or "")
        approved_by = manifest.get("human_approved_by")
        if overall == "PUBLISHABLE" and approved_by:
            states = ["done", "done", "done", "done"]
        elif overall == "PUBLISHABLE":
            states = ["done", "done", "done", "active"]
        else:
            states = ["done", "done", "blocked", "pending"]

    steps_meta = [
        ("Step 1", "Campus Inputs", "Name & college rules"),
        ("Step 2", "Draft 8 Chapters", "Law + verified guides"),
        ("Step 3", "Safety Audit", "Citations & gate checks"),
        ("Step 4", "Counsellor Sign-Off", "Approve & publish"),
    ]
    cls_map = {
        "done": "sop-step-pill sop-step-pill-done",
        "active": "sop-step-pill sop-step-pill-active",
        "blocked": "sop-step-pill sop-step-pill-blocked",
        "pending": "sop-step-pill",
    }
    cards_html = "".join(
        f'<div class="{cls_map[st_state]}">'
        f'<div class="sop-step-num">{num}</div>'
        f'<div class="sop-step-name">{name}</div>'
        f'<div class="sop-step-desc">{desc}</div>'
        f"</div>"
        for (num, name, desc), st_state in zip(steps_meta, states)
    )
    st.markdown(f'<div class="sop-stepper">{cards_html}</div>', unsafe_allow_html=True)


def _render_home_bento_cards() -> None:
    """Render 4 React-style Bento cards explaining core safeguards in plain English."""
    st.markdown(
        """
        <div class="aegis-bento-grid">
            <div class="aegis-bento-card aegis-bento-blue">
                <div class="aegis-bento-icon">⚖️</div>
                <div class="aegis-bento-title">Helplines &amp; Law Locked</div>
                <div class="aegis-bento-desc">Emergency numbers (112, 14416) and student legal rights stay word-for-word.</div>
            </div>
            <div class="aegis-bento-card aegis-bento-teal">
                <div class="aegis-bento-icon">🏫</div>
                <div class="aegis-bento-title">Tailored to Your Campus</div>
                <div class="aegis-bento-desc">Blends your hostel timings, clinic hours, and warden contacts automatically.</div>
            </div>
            <div class="aegis-bento-card aegis-bento-indigo">
                <div class="aegis-bento-icon">🛡️</div>
                <div class="aegis-bento-title">Auto-Checks Every Draft</div>
                <div class="aegis-bento-desc">Catches blank fields, conflicting steps, or unsupported claims before review.</div>
            </div>
            <div class="aegis-bento-card aegis-bento-emerald">
                <div class="aegis-bento-icon">🩺</div>
                <div class="aegis-bento-title">Counsellor Approval Gate</div>
                <div class="aegis-bento-desc">Nothing goes live until a campus counsellor verifies and signs off.</div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def _get_project_usage_inr(manifest: dict[str, Any] | None) -> tuple[float | None, int, float, int]:
    """Compute (run_inr, run_calls, project_total_inr, project_total_calls) dynamically from outputs/."""
    try:
        rate = float(os.getenv("SOP_USD_TO_INR", "85.0"))
    except ValueError:
        rate = 85.0

    project_usd = 0.0
    project_calls = 0
    for rname in list_runs():
        m = safe_read_json(OUTPUTS_DIR / rname / "run_manifest.json")
        if not m:
            continue
        u = m.get("usage_summary")
        if isinstance(u, dict) and u:
            project_calls += int(u.get("api_calls") or 0)
            if u.get("cost_usd") is not None:
                project_usd += float(u["cost_usd"])

    run_inr: float | None = None
    run_calls = 0
    if manifest:
        u = manifest.get("usage_summary")
        if isinstance(u, dict) and u:
            run_calls = int(u.get("api_calls") or 0)
            if u.get("cost_usd") is not None:
                run_inr = float(u["cost_usd"]) * rate
        elif str(manifest.get("provider") or "mock") == "mock":
            run_inr = 0.0

    return run_inr, run_calls, project_usd * rate, project_calls


def _render_header(manifest: dict[str, Any] | None, selected_run: str | None) -> None:
    """Render the colorful gradient Hero banner with live Rupee credits & API calls at the top."""
    run_inr, run_calls, proj_inr, proj_calls = _get_project_usage_inr(manifest)

    if not selected_run or manifest is None:
        eyebrow = "CAMPUS CRISIS GOVERNANCE"
        title = "Safer Campus Crisis Playbooks, Verified Before Release."
        subtitle = (
            "Turn national mental-health rules and your college contacts into an action-ready "
            "emergency guide — checked for safety and approved by counsellors."
        )
        pill_html = '<span class="sop-pill sop-pill-neutral">Ready to Create</span>'
        credits_bar = (
            f"<span><strong>Project Credits Used:</strong> &#8377;{proj_inr:.2f} "
            f"({proj_calls} API calls across saved playbooks)</span>"
        )
    else:
        chapters_map = manifest.get("chapters") or {}
        passed_count = sum(
            1
            for cp in chapters_map.values()
            if isinstance(cp, dict) and cp.get("status") == ChapterStatus.ACCEPTED_PASS.value
        )
        total_count = len(CHAPTER_SPECS)
        overall = str(manifest.get("overall_status") or "UNKNOWN")
        approved_by = manifest.get("human_approved_by")
        friendly_title = _display_playbook_name(selected_run)

        eyebrow = "ACTIVE CAMPUS PLAYBOOK"
        title = html.escape(friendly_title)
        subtitle = f"{passed_count} of {total_count} chapters passed safety & citation checks" + (
            f" · Approved by {html.escape(str(approved_by))}" if approved_by else ""
        )
        run_cost_str = f"&#8377;{run_inr:.2f}" if run_inr is not None else "Not metered"
        credits_bar = (
            f"<span><strong>This Playbook:</strong> {run_cost_str} ({run_calls} API calls) "
            f"&nbsp;&middot;&nbsp; <strong>Project Total:</strong> &#8377;{proj_inr:.2f} ({proj_calls} calls)</span>"
        )

        if overall == "PUBLISHABLE" and approved_by:
            pill_html = '<span class="sop-pill sop-pill-success">Approved &amp; Ready</span>'
        elif overall == "PUBLISHABLE":
            pill_html = '<span class="sop-pill sop-pill-success">Ready for Counsellor Sign-Off</span>'
        elif overall == "BLOCKED":
            pill_html = '<span class="sop-pill sop-pill-danger">Needs Attention (Blocked)</span>'
        elif overall == "STATIC_ERROR":
            pill_html = '<span class="sop-pill sop-pill-danger">Static Law Check Failed</span>'
        else:
            pill_html = f'<span class="sop-pill sop-pill-warn">{html.escape(overall)}</span>'

    st.markdown(
        f"""
        <div class="aegis-hero">
            <div class="aegis-hero-top">
                <div>
                    <div class="aegis-eyebrow">{eyebrow}</div>
                    <h1 class="aegis-hero-title">{title}</h1>
                    <p class="aegis-hero-sub">{subtitle}</p>
                </div>
                <div>{pill_html}</div>
            </div>
            <div class="aegis-hero-badges" style="margin-top:0.85rem;">
                <span class="aegis-glass-badge">{credits_bar}</span>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    if not selected_run or manifest is None:
        _render_home_bento_cards()
    else:
        _render_workflow_stepper(manifest, selected_run)


def _render_new_run_launcher() -> None:
    """Render elevated white card to create a new playbook or preview an example."""
    with st.container(border=True, key="launcher_card"):
        st.markdown("#### Create Your Campus Playbook")
        c1, c2 = st.columns([1.4, 1.0])
        run_name_input = c1.text_input(
            "1. Name your playbook",
            key="run_name_input",
            max_chars=40,
            placeholder="e.g. campus_handbook_2026",
        )
        has_live_key = bool(os.getenv("OPENAI_API_KEY") or os.getenv("SOP_API_KEY"))
        live_model = os.getenv("SOP_MODEL") or os.getenv("OPENAI_MODEL") or "gpt-4o-mini"
        live_base = os.getenv("OPENAI_BASE_URL") or os.getenv("SOP_BASE_URL") or "https://api.openai.com/v1"
        live_host = re.sub(r"^https?://", "", live_base).split("/")[0]

        mode_labels = {
            "openai": f"Live AI · {live_model}" + (" (Ready)" if has_live_key else " (Needs API key)"),
            "mock": "Offline Demo (No API key needed)",
            "groq": "Groq AI",
            "gemini": "Google Gemini",
        }
        provider_options = ["openai", "mock", "groq", "gemini"] if has_live_key else ["mock", "openai", "groq", "gemini"]
        provider = c2.selectbox(
            "2. Choose drafting engine",
            options=provider_options,
            format_func=lambda k: mode_labels[k],
            index=0,
        )
        if provider == "openai" and has_live_key:
            st.caption(f"Connected to `{live_model}` via `{live_host}`.")

        uploaded_files = st.file_uploader(
            "3. Upload your college hostel or clinic rules (Optional)",
            type=["pdf", "md", "txt", "yaml", "yml", "json"],
            accept_multiple_files=True,
            help="Attach sanitized campus clinic hours, warden contacts, or local guidelines.",
        )

        fault_scenario: str | None = None
        if provider == "mock":
            with st.expander("Safety Stress-Test (Optional · Offline Demo)", expanded=False):
                st.caption("Simulate a mistake (such as conflicting contacts or a blank draft) to see how AegisCampus catches or fixes it.")
                fault_scenario = st.selectbox(
                    "Choose a test scenario",
                    options=MOCK_SCENARIOS,
                    format_func=lambda s: MOCK_SCENARIO_LABELS.get(s, s),
                    index=0,
                )

        b1, b2 = st.columns([1.5, 1.0])
        run_clicked = b1.button("Build & Audit Playbook", type="primary", width="stretch")
        sample_clicked = b2.button(
            "Preview Passing Example",
            width="stretch",
            disabled=not (OUTPUTS_DIR / "verify_full" / "run_manifest.json").exists(),
        )

    if sample_clicked:
        st.session_state["selected_run"] = "verify_full"
        st.session_state["last_cli_feedback"] = None
        st.rerun()

    if run_clicked:
        _execute_pipeline_action(
            action="run",
            run_name_input=run_name_input,
            provider=provider,
            fault_scenario=fault_scenario,
            uploaded_files=uploaded_files or [],
        )


def _ensure_playbook_pdf(
    run_dir: Path,
    selected_run: str,
    manifest: dict[str, Any] | None,
) -> tuple[Path | None, Path | None]:
    """Ensure published_sop.tex and published_sop.pdf exist and stay current for the run."""
    if not run_dir.exists():
        return None, None

    chapters: dict[str, Any] = dict((manifest or {}).get("chapters") or {})
    for spec in CHAPTER_SPECS:
        if spec.id not in chapters:
            ch_data = safe_read_json(run_dir / f"{spec.id}.json")
            if isinstance(ch_data, dict):
                chapters[spec.id] = ch_data
    if not chapters:
        return None, None

    tex_path = run_dir / "published_sop.tex"
    pdf_path = run_dir / "published_sop.pdf"
    manifest_path = run_dir / "run_manifest.json"
    signoff_path = run_dir / "human_signoff.json"

    src_mtime = 0.0
    for p in (manifest_path, signoff_path):
        if p.exists():
            src_mtime = max(src_mtime, p.stat().st_mtime)

    needs_build = (
        not pdf_path.exists()
        or not tex_path.exists()
        or pdf_path.stat().st_size == 0
        or (src_mtime > 0 and pdf_path.stat().st_mtime < src_mtime)
    )
    if needs_build:
        signoff = safe_read_json(signoff_path)
        byod_dir = INPUTS_DIR / selected_run
        tex_path, pdf_path, _ = generate_playbook_latex_and_pdf(
            run_dir=run_dir,
            run_id=selected_run,
            chapters=chapters,
            aggregate_score=(manifest or {}).get("diagnostic_only_mean"),
            min_chapter_score=(manifest or {}).get("min_chapter_score"),
            overall_status=str((manifest or {}).get("overall_status") or "DRAFT"),
            provider=str((manifest or {}).get("provider") or "mock"),
            signoff=signoff,
            static_dir=PROJECT_ROOT / "static_canonical",
            kb_dir=KB_DIR,
            college_docs_dir=byod_dir if byod_dir.exists() else None,
        )
    return tex_path, pdf_path


def _render_active_run_toolbar(run_dir: Path, selected_run: str, manifest: dict[str, Any] | None) -> None:
    """Render sleek single-row contextual toolbar with LaTeX PDF export."""
    md_path = run_dir / "published_sop.md"
    tex_path, pdf_path = _ensure_playbook_pdf(run_dir, selected_run, manifest)
    default_provider = str((manifest or {}).get("provider") or "mock")
    provider_options = ["mock", "groq", "gemini", "openai"]
    prov_idx = provider_options.index(default_provider) if default_provider in provider_options else 0

    if pdf_path and pdf_path.exists():
        t1, t2, t3 = st.columns([2.55, 1.25, 1.15], vertical_alignment="center")
    else:
        t1, t3 = st.columns([3.75, 1.15], vertical_alignment="center")
        t2 = None

    with t1:
        if manifest and manifest.get("college_docs_hashes"):
            doc_count = len(manifest["college_docs_hashes"])
            st.caption(f"Tailored with {doc_count} uploaded college document(s) · LaTeX PDF ready.")
        elif manifest and manifest.get("overall_status") == "BLOCKED":
            st.caption("Blocked by a safety or quality gate — review Tab 1 or repair via Manage Playbook.")
        else:
            st.caption("LaTeX PDF ready — preview in Tab 2, download, or record counsellor sign-off.")

    if t2 is not None and pdf_path and pdf_path.exists():
        with t2:
            st.download_button(
                "⬇ Download PDF",
                data=pdf_path.read_bytes(),
                file_name=f"{selected_run}_playbook.pdf",
                mime="application/pdf",
                type="primary",
                width="stretch",
            )

    with t3:
        with st.popover("⚙ Manage Playbook", width="stretch"):
            if tex_path and tex_path.exists():
                st.download_button(
                    "⬇ Download LaTeX (.tex)",
                    data=tex_path.read_text(encoding="utf-8"),
                    file_name=f"{selected_run}_playbook.tex",
                    mime="text/plain",
                    width="stretch",
                )
            if md_path.exists():
                st.download_button(
                    "⬇ Download Markdown (.md)",
                    data=md_path.read_text(encoding="utf-8"),
                    file_name=f"{selected_run}_published_sop.md",
                    mime="text/markdown",
                    width="stretch",
                )
            if (tex_path and tex_path.exists()) or md_path.exists():
                st.divider()

            provider = st.selectbox("Drafting Mode", options=provider_options, index=prov_idx, key="active_provider")
            fault_scenario: str | None = None
            if provider == "mock":
                fault_scenario = st.selectbox(
                    "Safety Stress-Test Scenario",
                    options=MOCK_SCENARIOS,
                    format_func=lambda s: MOCK_SCENARIO_LABELS.get(s, s),
                    index=0,
                    key="active_fault",
                )

            uploaded_files = st.file_uploader(
                "Add / Update College Docs",
                type=["pdf", "md", "txt", "yaml", "yml", "json"],
                accept_multiple_files=True,
                key="active_byod",
            )

            a1, a2 = st.columns(2)
            rerun_clicked = a1.button("Re-run", type="primary", width="stretch", key="active_rerun")
            resume_clicked = a2.button("Resume", width="stretch", key="active_resume")

            st.divider()
            repair_target = st.selectbox("Repair Chapter", options=[s.id for s in CHAPTER_SPECS], index=1, key="active_repair_ch")
            repair_clicked = st.button("Repair Selected Chapter", width="stretch", key="active_repair_btn")

    if rerun_clicked or resume_clicked or repair_clicked:
        action = "run" if rerun_clicked else ("resume" if resume_clicked else "repair")
        _execute_pipeline_action(
            action=action,
            run_name_input=selected_run,
            provider=provider,
            fault_scenario=fault_scenario,
            uploaded_files=uploaded_files or [],
            repair_chapters=repair_target if action == "repair" else None,
        )


def _render_tab_scorecard(manifest: dict[str, Any] | None, run_dir: Path | None) -> None:
    """Render Tab 1: High-signal KPIs, gates, 8-chapter matrix, and 7-parameter rubric inspector."""
    if not run_dir or not manifest:
        st.info("Create a playbook above or click **Preview Passing Example** to explore the 8-chapter safety scorecard.")
        return

    chapters_map = manifest.get("chapters") or {}
    passed_count = sum(
        1
        for cp in chapters_map.values()
        if isinstance(cp, dict) and cp.get("status") == ChapterStatus.ACCEPTED_PASS.value
    )
    total_count = len(CHAPTER_SPECS)

    eff = float(manifest.get("effective_publishable_score") or 0.0)
    diag = manifest.get("diagnostic_only_mean")
    min_sc = manifest.get("min_chapter_score")
    approved_by = manifest.get("human_approved_by")
    overall = str(manifest.get("overall_status") or "UNKNOWN")

    if approved_by:
        signoff_text = "Approved"
    elif overall == "PUBLISHABLE":
        signoff_text = "Pending"
    else:
        signoff_text = "Locked"

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Publication Score", f"{eff:.0f} / 100", help="Must reach 85+ with zero safety gate failures to publish.")
    m2.metric("Chapter Average", f"{diag:.0f} / 100" if diag is not None else "N/A", help="Average score across all audited chapters.")
    m3.metric(
        "Chapters Passing",
        f"{passed_count} / {total_count}",
        help=f"Minimum chapter score: {min_sc:.1f}/100 (80+ required per chapter)." if min_sc is not None else None,
    )
    m4.metric("Counsellor Sign-Off", signoff_text, help="Requires human counsellor approval in Tab 4 before release.")

    gates = manifest.get("active_hard_fail_gates") or []
    reasons = manifest.get("block_reasons") or []
    if gates or reasons:
        st.subheader("Why Publication Is Blocked")
        for g in gates:
            st.error(f"**{g}** — {plain_english_error(str(g))}")
        for r in reasons:
            st.warning(str(r))

    st.subheader("8-Chapter Safety Scorecard")
    st.caption("Each chapter covers one part of a campus crisis response. Every chapter must pass with 80+ points.")
    st.dataframe(build_scorecard_table(manifest, run_dir), width="stretch", hide_index=True)

    # 7-Parameter Rubric Breakdown Inspector
    st.subheader("7-Parameter Rubric Breakdown")
    rubric_ch = st.selectbox(
        "Inspect rubric criteria for chapter",
        options=[f"{s.id} — {s.title}" for s in CHAPTER_SPECS],
        key="scorecard_rubric_ch",
    )
    sel_cid = rubric_ch.split(" — ", 1)[0]
    ch_data = chapters_map.get(sel_cid) or safe_read_json(run_dir / f"{sel_cid}.json")
    rubric = (ch_data or {}).get("audit", {}).get("rubric") if isinstance(ch_data, dict) else None
    if isinstance(rubric, dict):
        criteria_keys = [
            "schema_completeness",
            "legal_accuracy",
            "clinical_safety",
            "evidence_integrity",
            "static_fidelity",
            "cross_chapter_consistency",
            "operational_clarity",
        ]
        c_left, c_right = st.columns(2)
        for idx, k in enumerate(criteria_keys):
            item = rubric.get(k)
            if not isinstance(item, dict):
                continue
            weight = float(item.get("weight") or 1.0)
            score = float(item.get("score") or 0.0)
            pct = max(0.0, min(100.0, (score / weight) * 100.0 if weight else 0.0))
            bar_color = "#16a34a" if pct >= 80 else ("#d97706" if pct >= 50 else "#dc2626")
            target_col = c_left if idx % 2 == 0 else c_right
            target_col.markdown(
                f"""
                <div class="sop-rubric-row">
                    <div class="sop-rubric-head">
                        <span>{html.escape(str(item.get('parameter') or k))}</span>
                        <span>{score:.1f} / {weight:.0f}</span>
                    </div>
                    <div class="sop-rubric-bar-bg">
                        <div class="sop-rubric-bar-fill" style="width:{pct:.0f}%; background-color:{bar_color};"></div>
                    </div>
                    <div class="sop-rubric-rationale">{html.escape(str(item.get('rationale') or ''))}</div>
                </div>
                """,
                unsafe_allow_html=True,
            )
    else:
        st.caption(f"No scored rubric available for {sel_cid}.")

    if manifest.get("college_docs_hashes"):
        with st.expander(f"Ingested College Documents ({len(manifest['college_docs_hashes'])})", expanded=False):
            for fname, digest in manifest["college_docs_hashes"].items():
                st.markdown(f"- `{fname}` — SHA-256 `{str(digest)[:16]}…`")


def _render_chapter_document(ch_id: str, ch_data: dict[str, Any]) -> list[str]:
    """Render a structured SOP chapter card and return its cited evidence IDs."""
    draft = ch_data.get("draft")
    status = str(ch_data.get("status") or "UNKNOWN")
    is_static = ch_id in STATIC_CHAPTER_IDS
    lock_pill = (
        '<span class="sop-pill sop-pill-neutral">Locked Law (Verbatim)</span>'
        if is_static
        else '<span class="sop-pill sop-pill-neutral">Verified Guideline</span>'
    )
    status_cls = "sop-pill-success" if status == ChapterStatus.ACCEPTED_PASS.value else "sop-pill-danger"

    st.markdown(
        f"""
        <div style="display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap; gap:0.5rem; margin-bottom:0.4rem;">
            <h3 style="margin:0;">{html.escape(ch_id)} · {html.escape(str((draft or {}).get('title', '')))}</h3>
            <div style="display:flex; gap:0.4rem;">
                {lock_pill}
                <span class="sop-pill {status_cls}">{html.escape(status)}</span>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    cited_ids: list[str] = []
    if not isinstance(draft, dict):
        st.warning(f"No validated draft available. Issues: {format_chapter_errors(ch_data)}")
        return cited_ids

    if draft.get("summary"):
        st.markdown(f"> {draft['summary']}")

    for step in draft.get("steps") or []:
        ev_list = [str(e) for e in (step.get("evidence_ids") or [])]
        cited_ids.extend(ev_list)
        sla_html = (
            f'<span class="sop-chip">SLA: {html.escape(str(step["sla_minutes"]))}m</span>'
            if step.get("sla_minutes") is not None
            else ""
        )
        contact_html = (
            f'<span class="sop-chip sop-chip-muted">{html.escape(str(step["contact"]))}</span>'
            if step.get("contact")
            else ""
        )
        cits_text = ", ".join(ev_list) if ev_list else "None"
        st.markdown(
            f"""
            <div class="sop-step-card">
                <div class="sop-step-head">
                    <span class="sop-step-owner">{html.escape(str(step.get('order', '')))}. {html.escape(str(step.get('owner', '')))}</span>
                    <span class="sop-step-meta">{sla_html}{contact_html}</span>
                </div>
                <div class="sop-step-body">{html.escape(str(step.get('action', '')))}</div>
                <div class="sop-step-cits">Sources: {html.escape(cits_text)}</div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    prohibited = draft.get("prohibited_actions") or []
    if prohibited:
        items_html = "".join(f"<li>{html.escape(str(p))}</li>" for p in prohibited)
        st.markdown(
            f"""
            <div class="sop-prohibited-box">
                <div class="sop-prohibited-title">Prohibited Actions</div>
                <ul style="margin:0; padding-left:1.2rem; color:#7f1d1d; font-size:0.88rem;">{items_html}</ul>
            </div>
            """,
            unsafe_allow_html=True,
        )
    return cited_ids


def _render_pdf_preview(run_dir: Path, selected_run: str) -> None:
    """Render crisp, readable LaTeX PDF pages inline alongside download controls."""
    manifest = safe_read_json(run_dir / "run_manifest.json")
    tex_path, pdf_path = _ensure_playbook_pdf(run_dir, selected_run, manifest)
    if not pdf_path or not pdf_path.exists():
        st.warning("No chapters are available yet to compile into a LaTeX PDF.")
        return

    c1, c2, c3 = st.columns([2.2, 1.1, 1.1], vertical_alignment="center")
    c1.caption("Compiled from LaTeX (`.tex`) into a formatted, print-ready A4 PDF document.")
    c2.download_button(
        "⬇ Download PDF",
        data=pdf_path.read_bytes(),
        file_name=f"{selected_run}_playbook.pdf",
        mime="application/pdf",
        type="primary",
        width="stretch",
        key="tab2_pdf_dl",
    )
    if tex_path and tex_path.exists():
        c3.download_button(
            "⬇ LaTeX Source (.tex)",
            data=tex_path.read_text(encoding="utf-8"),
            file_name=f"{selected_run}_playbook.tex",
            mime="text/plain",
            width="stretch",
            key="tab2_tex_dl",
        )

    doc = pymupdf.open(str(pdf_path))
    try:
        for idx, page in enumerate(doc, start=1):
            pix = page.get_pixmap(dpi=150)
            with st.container(border=True):
                st.caption(f"Page {idx} of {len(doc)}")
                st.image(pix.tobytes("png"), width="stretch")
    finally:
        doc.close()

    if tex_path and tex_path.exists():
        with st.expander("View Generated LaTeX Source (.tex)", expanded=False):
            st.code(tex_path.read_text(encoding="utf-8"), language="latex")


def _render_tab_reader(run_dir: Path | None, selected_run: str | None) -> None:
    """Render Tab 2: LaTeX PDF Preview, Chapter + Sources, or Full Playbook view."""
    if not run_dir or not selected_run:
        st.info("Create or select a playbook to read its LaTeX PDF, inspect chapters, and verify cited sources.")
        return

    st.caption("View the compiled LaTeX PDF or inspect each chapter side-by-side with its backing legal & campus sources.")
    c_mode, c_ch = st.columns([1.65, 1.65], vertical_alignment="bottom")
    view_mode = c_mode.radio(
        "Reading View",
        options=["LaTeX PDF Preview", "Chapter + Sources", "Full 8-Chapter Playbook"],
        horizontal=True,
        key="reader_mode",
    )

    if view_mode == "LaTeX PDF Preview":
        _render_pdf_preview(run_dir, selected_run)
        return

    if view_mode == "Full 8-Chapter Playbook":
        md_path = run_dir / "published_sop.md"
        if md_path.exists():
            st.markdown(md_path.read_text(encoding="utf-8"))
        else:
            for spec in CHAPTER_SPECS:
                ch_data = safe_read_json(run_dir / f"{spec.id}.json")
                if ch_data:
                    _render_chapter_document(spec.id, ch_data)
                    st.divider()
        return

    ch_label = c_ch.selectbox(
        "Choose Chapter to Read",
        options=[f"{s.id} · {s.title}" for s in CHAPTER_SPECS],
        key="reader_ch",
    )
    ch_id = ch_label.split(" · ", 1)[0]
    ch_data = safe_read_json(run_dir / f"{ch_id}.json")
    if ch_data is None:
        st.warning(f"No data saved for {ch_id} in run `{selected_run}`.")
        return

    citation_map = resolve_citation_passages(selected_run)
    left_col, right_col = st.columns([1.3, 1.0], gap="large")

    with left_col:
        cited_ids = _render_chapter_document(ch_id, ch_data)

    with right_col:
        unique_cits = list(dict.fromkeys(cited_ids or ch_data.get("evidence_ids") or []))
        st.markdown(f"#### Backing Sources ({len(unique_cits)})")
        if not unique_cits:
            st.caption("No citations recorded for this chapter.")
        for idx, cid in enumerate(unique_cits):
            chunk = citation_map.get(cid)
            if chunk is None:
                st.error(f"`{cid}` — Citation passage not found in corpus or college docs.")
            else:
                with st.expander(f"{cid} · {chunk.corpus} (Tier {chunk.authority_tier})", expanded=(idx < 2)):
                    st.caption(f"Doc `{chunk.doc_id}` · Page/Line `{chunk.page_number}` · Section `{chunk.section_ref}`")
                    st.write(chunk.text)


def _render_tab_audit_log(manifest: dict[str, Any] | None, run_dir: Path | None) -> None:
    """Render Tab 3: Clean Fault, Repair & Event Trace summary without raw JSON walls."""
    if not run_dir or not manifest:
        st.info("Launch or select a run to inspect audit history, repairs, and event traces.")
        return

    events = safe_read_events(run_dir)
    quarantined = [e for e in events if e.get("event") == "PROMPT_INJECTION_QUARANTINED"]
    conflicts = manifest.get("consistency_conflicts") or []

    total_attempts = 0
    repair_attempts = 0
    chapter_records: list[tuple[str, dict[str, Any]]] = []
    for spec in CHAPTER_SPECS:
        ch_data = safe_read_json(run_dir / f"{spec.id}.json")
        if not ch_data:
            continue
        chapter_records.append((spec.id, ch_data))
        atts = ch_data.get("attempts") or []
        total_attempts += len(atts)
        repair_attempts += sum(1 for a in atts if a.get("kind") != "initial")

    st.caption("Audit trail showing every safety check, automatic self-repair, and blocked prompt-injection attempt.")
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Drafts Generated", str(total_attempts))
    k2.metric("Auto-Repairs Run", str(repair_attempts))
    k3.metric("Rule Contradictions", str(len(conflicts)))
    k4.metric("Unsafe Inputs Blocked", str(len(quarantined)))

    if conflicts:
        st.subheader("Cross-Chapter Contradictions")
        for cmsg in conflicts:
            st.error(str(cmsg))

    if quarantined:
        st.subheader("Quarantined Prompt-Injection Chunks")
        st.dataframe(quarantined, width="stretch", hide_index=True)

    st.subheader("Chapter Execution & Repair History")
    for cid, ch_data in chapter_records:
        attempts = ch_data.get("attempts") or []
        has_issues = len(attempts) > 1 or ch_data.get("status") != ChapterStatus.ACCEPTED_PASS.value
        with st.expander(
            f"{cid} — {ch_data.get('status')} ({len(attempts)} attempt{'s' if len(attempts) != 1 else ''})",
            expanded=has_issues,
        ):
            for att in attempts:
                errs = att.get("errors") or []
                repaired = att.get("repaired_fields") or []
                st.markdown(
                    f"**Attempt {att.get('attempt_number')}** (`{att.get('kind')}`) · "
                    f"Repaired: `{repaired}` · Errors: `{errs}`"
                )
                if att.get("raw_output"):
                    if st.toggle(
                        f"Show raw JSON (Attempt {att.get('attempt_number')})",
                        key=f"raw_json_{cid}_{att.get('attempt_number')}",
                    ):
                        st.code(att.get("raw_output", ""), language="json")

    st.subheader("Structured Event Timeline")
    if events:
        formatted_events = [
            {
                "Timestamp": e.get("ts") or e.get("timestamp") or "",
                "Event": e.get("event") or "",
                "Chapter": e.get("chapter_id") or "—",
                "Details": ", ".join(
                    f"{k}={v}"
                    for k, v in e.items()
                    if k not in {"ts", "timestamp", "event", "chapter_id"}
                )
                or "—",
            }
            for e in events
        ]
        st.dataframe(formatted_events, width="stretch", hide_index=True)
    else:
        st.caption("No events recorded.")


def _render_tab_signoff(manifest: dict[str, Any] | None, run_dir: Path | None) -> None:
    """Render Tab 4: Structured Human Counsellor Review & Sign-Off form."""
    if not run_dir or not manifest:
        st.info("Launch or select a run before recording human sign-off.")
        return

    existing_signoff = safe_read_json(run_dir / "human_signoff.json")
    if existing_signoff:
        st.success(
            f"**{existing_signoff.get('decision')}** recorded by "
            f"{existing_signoff.get('reviewer_name')} ({existing_signoff.get('reviewer_role')}) "
            f"at {existing_signoff.get('recorded_at')}"
        )
        if existing_signoff.get("notes"):
            st.info(f"**Reviewer Notes:** {existing_signoff['notes']}")

    can_sign_off = manifest.get("overall_status") == "PUBLISHABLE"
    if not can_sign_off:
        st.error(
            "Sign-off is locked because this run is **BLOCKED** or incomplete. "
            "Resolve all hard-fail gates in **Overview & Scorecard** first."
        )

    with st.container(border=True):
        st.markdown("#### Counsellor Attestation & Publication Approval")
        st.caption("No AI-generated playbook can be published until a qualified campus counsellor verifies the rules and signs off below.")
        c1, c2 = st.columns(2)
        reviewer_name = c1.text_input("Reviewer Name", disabled=not can_sign_off, placeholder="e.g. Dr. A. Rao")
        reviewer_role = c2.selectbox(
            "Reviewer Role",
            options=["Campus Counsellor", "Nodal Wellness Officer", "Dean of Student Welfare"],
            disabled=not can_sign_off,
        )

        chk1 = st.checkbox(
            "I verified static legal clauses (CH-02) and emergency numbers (112, 14416) against official sources.",
            disabled=not can_sign_off,
        )
        chk2 = st.checkbox(
            "I inspected all dynamic steps and their cited college/statutory passages in Protocol Reader & Citations.",
            disabled=not can_sign_off,
        )
        chk3 = st.checkbox(
            "I confirm zero real student PII is present and institutional contacts are accurate.",
            disabled=not can_sign_off,
        )
        notes = st.text_area("Review Notes / Conditions", disabled=not can_sign_off, placeholder="Optional conditions or observations...")

        b1, b2 = st.columns(2)
        approve_btn = b1.button("Approve for Publication", type="primary", disabled=not can_sign_off, width="stretch")
        changes_btn = b2.button("Request Changes", disabled=not can_sign_off, width="stretch")

        if approve_btn or changes_btn:
            decision = "APPROVED" if approve_btn else "CHANGES_REQUESTED"
            try:
                record_human_signoff(
                    run_dir=run_dir,
                    reviewer_name=reviewer_name,
                    reviewer_role=reviewer_role,
                    decision=decision,
                    notes=notes,
                    checklist_confirmed=(chk1 and chk2 and chk3),
                )
                st.rerun()
            except Exception as exc:
                st.error(str(exc))


def main() -> None:
    load_dotenv(PROJECT_ROOT / ".env", override=False)
    st.set_page_config(
        page_title="AegisCampus — Crisis Response Governance",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    _inject_modern_styles()

    if "selected_run" not in st.session_state:
        st.session_state["selected_run"] = None
    if "last_cli_feedback" not in st.session_state:
        st.session_state["last_cli_feedback"] = None
    if "run_name_input" not in st.session_state:
        st.session_state["run_name_input"] = "campus_playbook_1"

    selected_run = st.session_state.get("selected_run")
    _render_sidebar(selected_run)

    run_dir = OUTPUTS_DIR / selected_run if selected_run else None
    manifest = safe_read_json(run_dir / "run_manifest.json") if run_dir else None

    _render_header(manifest, selected_run)

    feedback = st.session_state.get("last_cli_feedback")
    if isinstance(feedback, tuple) and len(feedback) == 3:
        code, stdout, stderr = feedback
        if code not in (0, 3):
            st.error(f"Pipeline exited with code {code}: {(stderr or stdout).strip()[:500]}")

    if selected_run is None or manifest is None:
        _render_new_run_launcher()
    else:
        _render_active_run_toolbar(run_dir, selected_run, manifest)

    tab1, tab2, tab3, tab4 = st.tabs(
        [
            "1. Safety Scorecard",
            "2. Read Playbook & Sources",
            "3. AI Safety Checks & Repairs",
            "4. Counsellor Sign-Off",
        ]
    )

    with tab1:
        _render_tab_scorecard(manifest, run_dir)
    with tab2:
        _render_tab_reader(run_dir, selected_run)
    with tab3:
        _render_tab_audit_log(manifest, run_dir)
    with tab4:
        _render_tab_signoff(manifest, run_dir)

    st.markdown(
        f'<div class="aegis-footer-note">{html.escape(SAFETY_BANNER_TEXT)}</div>',
        unsafe_allow_html=True,
    )


if __name__ == "__main__":
    main()
