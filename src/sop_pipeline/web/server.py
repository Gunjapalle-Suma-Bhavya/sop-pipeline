"""FastAPI REST + SSE server bridging AegisCampus React frontend with SOPPipelineRunner."""

from __future__ import annotations

import asyncio
import json
import os
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
import shutil
from typing import Any

from dotenv import load_dotenv
from fastapi import Cookie, FastAPI, File, Form, Header, HTTPException, Query, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from sop_pipeline.config import ConfigError, load_config
from sop_pipeline.engine import SOPPipelineRunner
from sop_pipeline.models import CHAPTER_SPECS, ChapterStatus, EvidenceChunk
from sop_pipeline.rag import ALLOWED_BYOD_EXTENSIONS, BYODValidationError, ingest_college_docs_dir, load_corpus_chunks
from sop_pipeline.utils import EventLogger, generate_playbook_latex_and_pdf, write_json_atomic
from .auth import AuthConflictError, AuthInvalidError, LocalAuthStore

RUN_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
STATIC_CHAPTER_IDS = {"CH-01", "CH-02", "CH-05"}

MOCK_SCENARIO_META: list[dict[str, str]] = [
    {"id": "ok", "label": "Normal Run (All Safety Checks Pass)", "description": "Standard passing run across all 8 chapters."},
    {"id": "placeholder", "label": "Blank or Incomplete Draft ('TBD')", "description": "Tests placeholder guard blocking TBD text."},
    {"id": "truncated_once", "label": "Cut-Off AI Reply (Auto-Recovers)", "description": "Simulates truncated JSON on Attempt 1 and recovery on Attempt 2."},
    {"id": "unsupported_claim", "label": "Claim Without a Verified Source", "description": "Simulates fabricated citation caught by deterministic verifier."},
    {"id": "ch03_contradiction", "label": "Conflicting Emergency Steps (Blocks)", "description": "Simulates CH-03 contradicting CH-01's 0-minute 112 escalation."},
    {"id": "timeout_ch04", "label": "Slow AI Timeout on One Chapter", "description": "Simulates timeout on CH-04 while independent chapters continue."},
    {"id": "audit_fail", "label": "Fails Safety Score Threshold (Blocks)", "description": "Simulates unsafe wording blocked by safety gate."},
    {"id": "audit_fail_once", "label": "Fails First Audit, Auto-Fixes on Retry", "description": "Simulates audit failure followed by targeted repair pass."},
    {"id": "contradiction_once", "label": "Conflict Caught & Auto-Fixed", "description": "Simulates cross-chapter conflict resolved via targeted repair."},
    {"id": "section3_scenario", "label": "Multi-Error Stress Test", "description": "Combines placeholder, contradiction, and timeout faults."},
]

ERROR_DESCRIPTIONS: dict[str, str] = {
    "PLACEHOLDER": "placeholder text left in a field (e.g. TBD or TODO)",
    "GATE_SCHEMA_OR_PLACEHOLDER": "invalid schema or placeholder text left in a field",
    "SCHEMA": "output did not match the required chapter JSON structure",
    "WRONG_CHAPTER": "generated chapter ID did not match the requested chapter",
    "UNSUPPORTED_CLAIM": "citation ID not found in retrieved evidence",
    "GATE_UNSUPPORTED_CLAIM": "claim unsupported by cited evidence",
    "GATE_SAFETY_VIOLATION": "unsafe, coercive, or repealed-statute wording detected",
    "GATE_STATIC_INTEGRITY": "static canonical checksum or helpline mismatch",
    "GATE_CROSS_CHAPTER_CONTRADICTION": "contradicts another chapter's sequence, SLA, or contacts",
    "GATE_INCOMPLETE_COVERAGE": "chapter missing, not generated, or skipped due to upstream failure",
    "PROVIDER_TIMEOUT": "model request timed out before completing",
    "TRUNCATED": "model response was cut off before finishing JSON",
    "INSUFFICIENT_EVIDENCE": "not enough relevant evidence found; pipeline abstained",
    "SOURCE_CONFLICT": "conflicting active sources at the same authority tier",
    "AUDITOR_FAILED": "AI auditor failed or timed out; chapter marked unaudited",
}


class SignoffRequest(BaseModel):
    reviewer_name: str = Field(min_length=1)
    reviewer_role: str = Field(min_length=1)
    decision: str = Field(pattern="^(APPROVED|CHANGES_REQUESTED)$")
    notes: str = ""
    checklist_confirmed: bool = False


class SignupRequest(BaseModel):
    full_name: str = Field(min_length=2, max_length=100)
    email: str = Field(min_length=5, max_length=160)
    institution: str = Field(default="", max_length=160)
    role: str = Field(default="Campus Counsellor", max_length=80)
    password: str = Field(min_length=8, max_length=128)


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=160)
    password: str = Field(min_length=1, max_length=128)


@dataclass
class RunJob:
    job_id: str
    run_id: str
    action: str
    provider: str
    status: str = "running"  # running | completed | failed
    exit_code: int | None = None
    overall_status: str | None = None
    error: str | None = None
    started_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    finished_at: str | None = None


def _default_project_root() -> Path:
    return Path(__file__).resolve().parents[3]


def _validate_run_name(run_name: str) -> str:
    cleaned = (run_name or "").strip()
    if not RUN_NAME_RE.fullmatch(cleaned):
        raise HTTPException(
            status_code=400,
            detail="Playbook name must be 1-40 characters of letters, numbers, hyphens, and underscores.",
        )
    return cleaned


def _safe_read_json(path: Path) -> dict[str, Any] | None:
    if not path.exists() or not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return None


def _safe_read_events(run_dir: Path) -> list[dict[str, Any]]:
    events_path = run_dir / "run_events.jsonl"
    if not events_path.exists():
        return []
    out: list[dict[str, Any]] = []
    try:
        for line in events_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
                if isinstance(obj, dict):
                    out.append(obj)
            except json.JSONDecodeError:
                continue
    except OSError:
        return []
    return out


def _plain_english_error(code: str) -> str:
    if code in ERROR_DESCRIPTIONS:
        return ERROR_DESCRIPTIONS[code]
    if code.startswith("SKIPPED_UPSTREAM_FAILED:"):
        deps = code.split(":", 1)[1]
        return f"skipped because upstream chapter(s) failed ({deps})"
    if code.startswith("AUDITOR_FAILED:"):
        return ERROR_DESCRIPTIONS["AUDITOR_FAILED"]
    return code


def _format_chapter_errors(ch_data: dict[str, Any]) -> list[str]:
    items: list[str] = []
    for err in ch_data.get("errors") or []:
        msg = _plain_english_error(str(err))
        if msg not in items:
            items.append(msg)
    audit = ch_data.get("audit")
    if isinstance(audit, dict):
        for gate in audit.get("hard_fail_gates") or []:
            msg = _plain_english_error(str(gate))
            if msg not in items:
                items.append(msg)
        for finding in audit.get("findings") or []:
            txt = str(finding).strip()
            if txt and txt not in items:
                items.append(txt)
    return items


def _usd_to_inr_rate() -> float:
    try:
        return float(os.getenv("SOP_USD_TO_INR", "85.0"))
    except ValueError:
        return 85.0


def _compute_run_usage_inr(manifest: dict[str, Any] | None, rate: float) -> tuple[float | None, int]:
    if not manifest:
        return None, 0
    u = manifest.get("usage_summary")
    if isinstance(u, dict) and u:
        calls = int(u.get("api_calls") or 0)
        if u.get("cost_usd") is not None:
            return round(float(u["cost_usd"]) * rate, 2), calls
        return (0.0 if manifest.get("provider") == "mock" else None), calls
    if manifest.get("provider") == "mock":
        return 0.0, 0
    return None, 0


def _list_run_names(outputs_dir: Path) -> list[str]:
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


def _is_example_run(run_name: str) -> bool:
    return run_name.startswith("verify_") or run_name.endswith("_verify")


def _friendly_run_title(run_name: str) -> str:
    if run_name == "verify_full":
        return "Sample Campus Playbook (All Passing)"
    if run_name == "verify_blocked":
        return "Sample Blocked Run (Safety Gate Demo)"
    return run_name.replace("_", " ").replace("-", " ").title()


def _ensure_pdf_exists(
    *,
    run_dir: Path,
    run_id: str,
    manifest: dict[str, Any] | None,
    static_dir: Path,
    kb_dir: Path,
    inputs_dir: Path,
) -> tuple[Path | None, Path | None]:
    tex_path = run_dir / "published_sop.tex"
    pdf_path = run_dir / "published_sop.pdf"
    if pdf_path.exists() and tex_path.exists():
        return tex_path, pdf_path

    chapters_map: dict[str, Any] = {}
    if manifest and isinstance(manifest.get("chapters"), dict):
        chapters_map = dict(manifest["chapters"])
    for spec in CHAPTER_SPECS:
        if spec.id not in chapters_map:
            ch = _safe_read_json(run_dir / f"{spec.id}.json")
            if ch:
                chapters_map[spec.id] = ch

    if not any(isinstance(c, dict) and c.get("draft") for c in chapters_map.values()):
        return (tex_path if tex_path.exists() else None), (pdf_path if pdf_path.exists() else None)

    signoff = _safe_read_json(run_dir / "human_signoff.json")
    byod_dir = inputs_dir / run_id
    eff = (manifest or {}).get("effective_publishable_score")
    diag = (manifest or {}).get("diagnostic_only_mean")
    agg = float(eff) if eff else (float(diag) if diag is not None else None)
    min_sc = (manifest or {}).get("min_chapter_score")

    out_tex, out_pdf, _ = generate_playbook_latex_and_pdf(
        run_dir=run_dir,
        run_id=run_id,
        chapters=chapters_map,
        aggregate_score=agg,
        min_chapter_score=float(min_sc) if min_sc is not None else None,
        overall_status=str((manifest or {}).get("overall_status") or "DRAFT"),
        provider=str((manifest or {}).get("provider") or "mock"),
        signoff=signoff,
        static_dir=static_dir,
        kb_dir=kb_dir,
        college_docs_dir=byod_dir if byod_dir.exists() else None,
    )
    return out_tex, out_pdf


def create_app(
    *,
    project_root: Path | None = None,
    outputs_dir: Path | None = None,
    inputs_dir: Path | None = None,
    kb_dir: Path | None = None,
    static_dir: Path | None = None,
    frontend_dist_dir: Path | None = None,
    auth_db_path: Path | None = None,
) -> FastAPI:
    """Create configured AegisCampus FastAPI application."""
    root = Path(project_root or _default_project_root())
    load_dotenv(root / ".env", override=False)

    out_base = Path(outputs_dir or root / "outputs")
    in_base = Path(inputs_dir or root / "inputs")
    kb_base = Path(kb_dir or root / "knowledge_base")
    static_base = Path(static_dir or root / "static_canonical")
    dist_dir = Path(frontend_dist_dir or root / "frontend" / "dist")
    auth_store = LocalAuthStore(auth_db_path or (out_base / ".aegiscampus_auth.db"))

    fastapi_app = FastAPI(title="AegisCampus SOP Governance API", version="1.0.0")
    fastapi_app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    jobs_lock = threading.Lock()
    jobs: dict[str, RunJob] = {}

    def _extract_token(
        aegis_session: str | None = Cookie(default=None),
        authorization: str | None = Header(default=None),
    ) -> str | None:
        if authorization and authorization.lower().startswith("bearer "):
            return authorization[7:].strip()
        return aegis_session

    @fastapi_app.post("/api/auth/signup")
    def auth_signup(body: SignupRequest, response: Response) -> dict[str, Any]:
        if not EMAIL_RE.fullmatch(body.email.strip()):
            raise HTTPException(status_code=400, detail="Please enter a valid email address.")
        try:
            user, token = auth_store.signup(
                full_name=body.full_name,
                email=body.email,
                password=body.password,
                institution=body.institution,
                role=body.role,
            )
        except AuthConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        response.set_cookie(
            key="aegis_session",
            value=token,
            httponly=True,
            samesite="lax",
            max_age=7 * 24 * 3600,
        )
        return {"authenticated": True, "user": user}

    @fastapi_app.post("/api/auth/login")
    def auth_login(body: LoginRequest, response: Response) -> dict[str, Any]:
        try:
            user, token = auth_store.login(email=body.email, password=body.password)
        except AuthInvalidError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        response.set_cookie(
            key="aegis_session",
            value=token,
            httponly=True,
            samesite="lax",
            max_age=7 * 24 * 3600,
        )
        return {"authenticated": True, "user": user}

    @fastapi_app.post("/api/auth/logout")
    def auth_logout(
        response: Response,
        aegis_session: str | None = Cookie(default=None),
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        token = _extract_token(aegis_session, authorization)
        auth_store.logout(token)
        response.delete_cookie("aegis_session")
        return {"authenticated": False}

    @fastapi_app.get("/api/auth/me")
    def auth_me(
        aegis_session: str | None = Cookie(default=None),
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        token = _extract_token(aegis_session, authorization)
        user = auth_store.get_user_by_token(token)
        return {"authenticated": user is not None, "user": user}

    def _run_summary(run_id: str, rate: float) -> dict[str, Any]:
        rdir = out_base / run_id
        manifest = _safe_read_json(rdir / "run_manifest.json")
        chapters_map = (manifest or {}).get("chapters") or {}
        passed = sum(
            1
            for cp in chapters_map.values()
            if isinstance(cp, dict) and cp.get("status") == ChapterStatus.ACCEPTED_PASS.value
        )
        run_inr, run_calls = _compute_run_usage_inr(manifest, rate)
        try:
            mtime = rdir.stat().st_mtime
        except OSError:
            mtime = 0.0
        return {
            "run_id": run_id,
            "display_name": _friendly_run_title(run_id),
            "overall_status": (manifest or {}).get("overall_status", "UNKNOWN"),
            "passed_count": passed,
            "total_count": len(CHAPTER_SPECS),
            "effective_publishable_score": (manifest or {}).get("effective_publishable_score", 0.0),
            "diagnostic_only_mean": (manifest or {}).get("diagnostic_only_mean"),
            "min_chapter_score": (manifest or {}).get("min_chapter_score"),
            "provider": (manifest or {}).get("provider", "mock"),
            "model": (manifest or {}).get("model", "mock-deterministic-v1"),
            "usage_inr": run_inr,
            "api_calls": run_calls,
            "human_approved_by": (manifest or {}).get("human_approved_by"),
            "college_docs_count": len((manifest or {}).get("college_docs_hashes") or {}),
            "is_example": _is_example_run(run_id),
            "has_pdf": (rdir / "published_sop.pdf").exists(),
            "updated_at": mtime,
        }

    @fastapi_app.get("/api/meta")
    def get_meta() -> dict[str, Any]:
        openai_key = bool(os.getenv("OPENAI_API_KEY") or os.getenv("SOP_API_KEY"))
        groq_key = bool(os.getenv("GROQ_API_KEY") or os.getenv("OPENAI_API_KEY") or os.getenv("SOP_API_KEY"))
        gemini_key = bool(os.getenv("GEMINI_API_KEY") or os.getenv("OPENAI_API_KEY") or os.getenv("SOP_API_KEY"))
        openai_model = os.getenv("SOP_MODEL") or os.getenv("OPENAI_MODEL") or "gpt-4o-mini"
        openai_base = os.getenv("OPENAI_BASE_URL") or os.getenv("SOP_BASE_URL") or "https://api.openai.com/v1"
        openai_host = re.sub(r"^https?://", "", openai_base).split("/")[0]
        return {
            "providers": [
                {
                    "id": "openai",
                    "label": f"Live AI · {openai_model}",
                    "model": openai_model,
                    "host": openai_host,
                    "ready": openai_key,
                },
                {
                    "id": "mock",
                    "label": "Offline Demo (No API key)",
                    "model": "mock-deterministic-v1",
                    "host": "local",
                    "ready": True,
                },
                {
                    "id": "groq",
                    "label": "Groq AI",
                    "model": os.getenv("GROQ_MODEL") or "openai/gpt-oss-120b",
                    "host": "api.groq.com",
                    "ready": groq_key,
                },
                {
                    "id": "gemini",
                    "label": "Google Gemini",
                    "model": os.getenv("GEMINI_MODEL") or "gemini-2.5-flash",
                    "host": "generativelanguage.googleapis.com",
                    "ready": gemini_key,
                },
            ],
            "chapters": [
                {
                    "id": s.id,
                    "title": s.title,
                    "chapter_type": s.chapter_type.value,
                    "dependencies": s.dependencies,
                    "is_static": s.id in STATIC_CHAPTER_IDS,
                }
                for s in CHAPTER_SPECS
            ],
            "mock_scenarios": MOCK_SCENARIO_META,
            "allowed_byod_extensions": sorted(ALLOWED_BYOD_EXTENSIONS),
            "safety_banner": (
                "Draft for human counsellor review. Synthetic institutional data only. "
                "Not for standalone emergency use (Call 112 or Tele-MANAS 14416)."
            ),
        }

    @fastapi_app.get("/api/usage")
    def get_usage() -> dict[str, Any]:
        rate = _usd_to_inr_rate()
        total_usd = 0.0
        total_calls = 0
        for run_id in _list_run_names(out_base):
            m = _safe_read_json(out_base / run_id / "run_manifest.json")
            if not m:
                continue
            u = m.get("usage_summary")
            if isinstance(u, dict) and u:
                total_calls += int(u.get("api_calls") or 0)
                if u.get("cost_usd") is not None:
                    total_usd += float(u["cost_usd"])
        return {
            "usd_to_inr": rate,
            "project_total_inr": round(total_usd * rate, 2),
            "project_total_calls": total_calls,
        }

    @fastapi_app.get("/api/runs")
    def list_runs() -> dict[str, Any]:
        rate = _usd_to_inr_rate()
        runs = [_run_summary(name, rate) for name in _list_run_names(out_base)]
        return {"runs": runs}

    @fastapi_app.delete("/api/runs/{run_id}")
    def delete_run(run_id: str) -> dict[str, Any]:
        safe_id = _validate_run_name(run_id)
        with jobs_lock:
            active_job = any(
                j.run_id == safe_id and j.status == "running"
                for j in jobs.values()
            )
        if active_job:
            raise HTTPException(status_code=409, detail="Cannot delete a playbook while a run is in progress.")
        rdir = out_base / safe_id
        if not rdir.exists():
            raise HTTPException(status_code=404, detail=f"Playbook '{safe_id}' not found.")
        shutil.rmtree(rdir)
        return {"deleted": True, "run_id": safe_id}

    @fastapi_app.get("/api/runs/{run_id}")
    def get_run_detail(run_id: str) -> dict[str, Any]:
        safe_id = _validate_run_name(run_id)
        rdir = out_base / safe_id
        if not rdir.exists():
            raise HTTPException(status_code=404, detail=f"Playbook '{safe_id}' not found.")

        rate = _usd_to_inr_rate()
        manifest = _safe_read_json(rdir / "run_manifest.json")
        chapters_map = (manifest or {}).get("chapters") or {}

        chapters_detail: list[dict[str, Any]] = []
        for spec in CHAPTER_SPECS:
            raw_ch = chapters_map.get(spec.id) or _safe_read_json(rdir / f"{spec.id}.json")
            if not isinstance(raw_ch, dict):
                chapters_detail.append(
                    {
                        "chapter_id": spec.id,
                        "title": spec.title,
                        "is_static": spec.id in STATIC_CHAPTER_IDS,
                        "status": "MISSING",
                        "score": None,
                        "hard_fail_gates": ["GATE_INCOMPLETE_COVERAGE"],
                        "plain_errors": ["chapter file missing from run artifacts"],
                        "draft": None,
                        "audit": None,
                        "attempts": [],
                        "evidence_ids": [],
                        "provisional": False,
                    }
                )
                continue

            audit = raw_ch.get("audit") if isinstance(raw_ch.get("audit"), dict) else None
            score: float | None = None
            gates: list[str] = []
            if audit:
                gates = [str(g) for g in audit.get("hard_fail_gates") or []]
                rubric = audit.get("rubric")
                if audit.get("scored") and isinstance(rubric, dict) and rubric.get("total_score") is not None:
                    score = round(float(rubric["total_score"]), 1)

            chapters_detail.append(
                {
                    "chapter_id": spec.id,
                    "title": spec.title,
                    "is_static": spec.id in STATIC_CHAPTER_IDS,
                    "status": str(raw_ch.get("status") or "UNKNOWN"),
                    "score": score,
                    "hard_fail_gates": gates,
                    "plain_errors": _format_chapter_errors(raw_ch),
                    "draft": raw_ch.get("draft"),
                    "audit": audit,
                    "attempts": raw_ch.get("attempts") or [],
                    "evidence_ids": raw_ch.get("evidence_ids") or [],
                    "provisional": bool(raw_ch.get("provisional", False)),
                }
            )

        run_inr, run_calls = _compute_run_usage_inr(manifest, rate)
        signoff = _safe_read_json(rdir / "human_signoff.json")
        events = _safe_read_events(rdir)
        byod_files = sorted(p.name for p in (in_base / safe_id).iterdir() if p.is_file()) if (in_base / safe_id).exists() else []

        return {
            "run_id": safe_id,
            "display_name": _friendly_run_title(safe_id),
            "manifest": manifest,
            "chapters": chapters_detail,
            "signoff": signoff,
            "events": events,
            "usage_inr": run_inr,
            "api_calls": run_calls,
            "has_pdf": (rdir / "published_sop.pdf").exists() or any(c["draft"] is not None for c in chapters_detail),
            "has_tex": (rdir / "published_sop.tex").exists() or any(c["draft"] is not None for c in chapters_detail),
            "has_md": (rdir / "published_sop.md").exists(),
            "uploaded_docs": byod_files,
        }

    @fastapi_app.get("/api/runs/{run_id}/citations")
    def get_run_citations(run_id: str) -> dict[str, Any]:
        safe_id = _validate_run_name(run_id)
        rdir = out_base / safe_id
        by_id: dict[str, dict[str, Any]] = {}

        if kb_base.exists():
            for chunk in load_corpus_chunks(kb_base):
                by_id[chunk.chunk_id] = chunk.model_dump(mode="json")

        byod_cache = rdir / "byod_chunks.json"
        if byod_cache.exists():
            try:
                for raw in json.loads(byod_cache.read_text(encoding="utf-8")):
                    c = EvidenceChunk.model_validate(raw)
                    by_id[c.chunk_id] = c.model_dump(mode="json")
            except Exception:
                pass

        byod_dir = in_base / safe_id
        if byod_dir.exists() and byod_dir.is_dir():
            try:
                byod_chunks, _ = ingest_college_docs_dir(byod_dir)
                for chunk in byod_chunks:
                    by_id[chunk.chunk_id] = chunk.model_dump(mode="json")
            except Exception:
                pass

        return {"run_id": safe_id, "citations": by_id}

    @fastapi_app.get("/api/runs/{run_id}/pdf")
    def get_run_pdf(run_id: str, download: int = Query(0)):
        safe_id = _validate_run_name(run_id)
        rdir = out_base / safe_id
        if not rdir.exists():
            raise HTTPException(status_code=404, detail=f"Playbook '{safe_id}' not found.")
        manifest = _safe_read_json(rdir / "run_manifest.json")
        _, pdf_path = _ensure_pdf_exists(
            run_dir=rdir,
            run_id=safe_id,
            manifest=manifest,
            static_dir=static_base,
            kb_dir=kb_base,
            inputs_dir=in_base,
        )
        if not pdf_path or not pdf_path.exists():
            raise HTTPException(status_code=404, detail="No generated chapters available to build PDF.")
        disposition = "attachment" if download else "inline"
        return FileResponse(
            path=pdf_path,
            media_type="application/pdf",
            headers={"Content-Disposition": f'{disposition}; filename="{safe_id}_playbook.pdf"'},
        )

    @fastapi_app.get("/api/runs/{run_id}/tex")
    def get_run_tex(run_id: str, download: int = Query(0)):
        safe_id = _validate_run_name(run_id)
        rdir = out_base / safe_id
        if not rdir.exists():
            raise HTTPException(status_code=404, detail=f"Playbook '{safe_id}' not found.")
        manifest = _safe_read_json(rdir / "run_manifest.json")
        tex_path, _ = _ensure_pdf_exists(
            run_dir=rdir,
            run_id=safe_id,
            manifest=manifest,
            static_dir=static_base,
            kb_dir=kb_base,
            inputs_dir=in_base,
        )
        if not tex_path or not tex_path.exists():
            raise HTTPException(status_code=404, detail="LaTeX source not available.")
        if download:
            return FileResponse(
                path=tex_path,
                media_type="text/plain; charset=utf-8",
                filename=f"{safe_id}_playbook.tex",
            )
        return PlainTextResponse(tex_path.read_text(encoding="utf-8"))

    @fastapi_app.get("/api/runs/{run_id}/md")
    def get_run_md(run_id: str):
        safe_id = _validate_run_name(run_id)
        md_path = out_base / safe_id / "published_sop.md"
        if not md_path.exists():
            raise HTTPException(status_code=404, detail="Markdown handbook available only on PUBLISHABLE runs.")
        return FileResponse(
            path=md_path,
            media_type="text/markdown; charset=utf-8",
            filename=f"{safe_id}_published_sop.md",
        )

    @fastapi_app.post("/api/runs/launch")
    async def launch_run(
        action: str = Form("run"),
        run_id: str = Form(...),
        provider: str = Form("mock"),
        fault_scenario: str | None = Form(None),
        repair_chapters: str | None = Form(None),
        files: list[UploadFile] = File(default=[]),
    ) -> dict[str, Any]:
        safe_id = _validate_run_name(run_id)
        if action not in {"run", "resume", "repair"}:
            raise HTTPException(status_code=400, detail=f"Unsupported action: {action}")
        if provider not in {"mock", "openai", "groq", "gemini"}:
            raise HTTPException(status_code=400, detail=f"Unsupported provider: {provider}")
        target_list = [c.strip() for c in (repair_chapters or "").split(",") if c.strip()] or None
        if action == "repair" and not target_list:
            raise HTTPException(status_code=400, detail="Select at least one chapter ID to repair.")

        college_dir: Path | None = None
        if files:
            target_dir = in_base / safe_id
            target_dir.mkdir(parents=True, exist_ok=True)
            for uf in files:
                raw_name = Path(uf.filename or "upload.txt").name
                safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", raw_name)
                if Path(safe_name).suffix.lower() not in ALLOWED_BYOD_EXTENSIONS:
                    raise HTTPException(status_code=400, detail=f"Unsupported upload extension: {raw_name}")
                content = await uf.read()
                if len(content) > 200 * 1024 * 1024:
                    raise HTTPException(status_code=400, detail=f"File exceeds 200MB limit: {raw_name}")
                (target_dir / safe_name).write_bytes(content)
            college_dir = target_dir
        elif (in_base / safe_id).exists() and any((in_base / safe_id).iterdir()):
            college_dir = in_base / safe_id

        job_id = uuid.uuid4().hex[:12]
        job = RunJob(job_id=job_id, run_id=safe_id, action=action, provider=provider)
        with jobs_lock:
            jobs[job_id] = job

        def _worker() -> None:
            try:
                cfg = load_config(
                    cli_overrides={
                        "provider": provider,
                        "run_id": safe_id,
                        "output_dir": out_base,
                        "knowledge_base_dir": kb_base,
                        "static_dir": static_base,
                        "college_docs_dir": college_dir,
                        "fault_scenario": fault_scenario if (provider == "mock" and fault_scenario and fault_scenario != "ok") else None,
                    }
                )
                runner = SOPPipelineRunner(cfg)
                manifest, code = runner.execute(mode=action, target_chapters=target_list)
                with jobs_lock:
                    job.exit_code = code
                    job.overall_status = manifest.overall_status
                    job.status = "completed"
                    job.finished_at = datetime.now(timezone.utc).isoformat()
            except (BYODValidationError, ConfigError) as exc:
                with jobs_lock:
                    job.exit_code = 2
                    job.error = str(exc)
                    job.status = "failed"
                    job.finished_at = datetime.now(timezone.utc).isoformat()
            except Exception as exc:
                with jobs_lock:
                    job.exit_code = 5
                    job.error = str(exc)
                    job.status = "failed"
                    job.finished_at = datetime.now(timezone.utc).isoformat()

        threading.Thread(target=_worker, daemon=True).start()
        return {"job_id": job_id, "run_id": safe_id, "status": "running"}

    @fastapi_app.get("/api/jobs/{job_id}")
    def get_job_status(job_id: str) -> dict[str, Any]:
        with jobs_lock:
            job = jobs.get(job_id)
            if job is None:
                raise HTTPException(status_code=404, detail="Job not found.")
            return {
                "job_id": job.job_id,
                "run_id": job.run_id,
                "action": job.action,
                "provider": job.provider,
                "status": job.status,
                "exit_code": job.exit_code,
                "overall_status": job.overall_status,
                "error": job.error,
                "started_at": job.started_at,
                "finished_at": job.finished_at,
            }

    @fastapi_app.get("/api/jobs/{job_id}/stream")
    async def stream_job_events(job_id: str):
        with jobs_lock:
            job = jobs.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Job not found.")

        events_file = out_base / job.run_id / "run_events.jsonl"

        async def _event_gen():
            yield f"data: {json.dumps({'type': 'started', 'job_id': job.job_id, 'run_id': job.run_id})}\n\n"
            sent_lines = 0
            if events_file.exists():
                try:
                    sent_lines = len(events_file.read_text(encoding="utf-8").splitlines())
                except OSError:
                    sent_lines = 0

            deadline = time.monotonic() + 600.0
            while time.monotonic() < deadline:
                if events_file.exists():
                    try:
                        lines = events_file.read_text(encoding="utf-8").splitlines()
                        while sent_lines < len(lines):
                            raw_line = lines[sent_lines].strip()
                            sent_lines += 1
                            if not raw_line:
                                continue
                            try:
                                ev_obj = json.loads(raw_line)
                                yield f"data: {json.dumps({'type': 'event', 'event': ev_obj})}\n\n"
                            except json.JSONDecodeError:
                                continue
                    except OSError:
                        pass

                with jobs_lock:
                    cur_status = job.status
                    cur_code = job.exit_code
                    cur_overall = job.overall_status
                    cur_err = job.error

                if cur_status in {"completed", "failed"}:
                    yield f"data: {json.dumps({'type': cur_status, 'exit_code': cur_code, 'overall_status': cur_overall, 'error': cur_err, 'run_id': job.run_id})}\n\n"
                    return

                await asyncio.sleep(0.25)

        return StreamingResponse(_event_gen(), media_type="text/event-stream")

    @fastapi_app.post("/api/runs/{run_id}/signoff")
    def post_signoff(run_id: str, body: SignoffRequest) -> dict[str, Any]:
        safe_id = _validate_run_name(run_id)
        rdir = out_base / safe_id
        manifest = _safe_read_json(rdir / "run_manifest.json")
        if manifest is None:
            raise HTTPException(status_code=404, detail="Run manifest not found; run the pipeline first.")
        if manifest.get("overall_status") != "PUBLISHABLE":
            raise HTTPException(status_code=400, detail="Cannot record human sign-off on a BLOCKED or incomplete run.")
        if not body.checklist_confirmed:
            raise HTTPException(status_code=400, detail="All safety review checklist confirmations must be checked.")

        payload = {
            "run_id": manifest.get("run_id", safe_id),
            "reviewer_name": body.reviewer_name.strip(),
            "reviewer_role": body.reviewer_role.strip(),
            "decision": body.decision,
            "notes": body.notes.strip(),
            "checklist_confirmed": True,
            "recorded_at": datetime.now(timezone.utc).isoformat(),
        }
        write_json_atomic(rdir / "human_signoff.json", payload)
        EventLogger(rdir / "run_events.jsonl").log(
            "HUMAN_SIGNOFF_RECORDED",
            reviewer=payload["reviewer_name"],
            role=payload["reviewer_role"],
            decision=body.decision,
        )
        if body.decision == "APPROVED":
            manifest["human_approved_by"] = f"{payload['reviewer_name']} ({payload['reviewer_role']})"
            write_json_atomic(rdir / "run_manifest.json", manifest)

        byod_dir = in_base / safe_id
        generate_playbook_latex_and_pdf(
            run_dir=rdir,
            run_id=safe_id,
            chapters=manifest.get("chapters") or {},
            aggregate_score=float(manifest.get("effective_publishable_score") or 0.0),
            min_chapter_score=(
                float(manifest["min_chapter_score"]) if manifest.get("min_chapter_score") is not None else None
            ),
            overall_status=str(manifest.get("overall_status") or "PUBLISHABLE"),
            provider=str(manifest.get("provider") or "mock"),
            signoff=payload,
            static_dir=static_base,
            kb_dir=kb_base,
            college_docs_dir=byod_dir if byod_dir.exists() else None,
        )
        return {"signoff": payload, "human_approved_by": manifest.get("human_approved_by")}

    # Serve prebuilt React SPA when frontend/dist exists
    assets_dir = dist_dir / "assets"
    if assets_dir.exists():
        fastapi_app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @fastapi_app.get("/{full_path:path}")
    def serve_spa(full_path: str):
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="API endpoint not found.")
        index_file = dist_dir / "index.html"
        if index_file.exists():
            return FileResponse(index_file)
        return HTMLResponse(
            "<h3>AegisCampus frontend build not found.</h3><p>Run <code>cd frontend &amp;&amp; npm install &amp;&amp; npm run build</code>.</p>",
            status_code=503,
        )

    return fastapi_app


app = create_app()
