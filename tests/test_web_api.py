"""Tests for the FastAPI + SSE backend serving the React AegisCampus frontend."""

from __future__ import annotations

import json
import time
from pathlib import Path

from fastapi.testclient import TestClient

from sop_pipeline.config import SOPConfig
from sop_pipeline.engine import SOPPipelineRunner
from sop_pipeline.providers import FaultInjectingMockProvider
from sop_pipeline.web import create_app


def _make_client(isolated_env: SOPConfig, tmp_path: Path) -> TestClient:
    root = Path(__file__).resolve().parents[1]
    app = create_app(
        project_root=root,
        outputs_dir=isolated_env.output_dir,
        inputs_dir=tmp_path / "inputs",
        kb_dir=isolated_env.knowledge_base_dir,
        static_dir=isolated_env.static_dir,
        auth_db_path=tmp_path / "auth_test.db",
    )
    return TestClient(app)


def test_web_api_meta_usage_and_launch_run_with_byod(isolated_env: SOPConfig, tmp_path: Path) -> None:
    client = _make_client(isolated_env, tmp_path)

    res_meta = client.get("/api/meta")
    assert res_meta.status_code == 200
    meta = res_meta.json()
    assert {p["id"] for p in meta["providers"]} == {"openai", "mock", "groq", "gemini"}
    assert len(meta["chapters"]) == 8

    res_usage = client.get("/api/usage")
    assert res_usage.status_code == 200
    assert res_usage.json()["project_total_inr"] == 0.0

    # Launch mock run with an uploaded BYOD markdown file
    res_launch = client.post(
        "/api/runs/launch",
        data={"action": "run", "run_id": "web_byod_demo", "provider": "mock"},
        files=[
            (
                "files",
                (
                    "hostel_manual.md",
                    b"# Hostel Crisis Policy\n\nCall 112 and Tele-MANAS 14416 immediately.\n",
                    "text/markdown",
                ),
            )
        ],
    )
    assert res_launch.status_code == 200
    job_id = res_launch.json()["job_id"]

    # Poll job until complete
    for _ in range(80):
        status_res = client.get(f"/api/jobs/{job_id}").json()
        if status_res["status"] in {"completed", "failed"}:
            break
        time.sleep(0.1)
    assert status_res["status"] == "completed"
    assert status_res["exit_code"] == 0
    assert status_res["overall_status"] == "PUBLISHABLE"

    # Verify runs list, run detail, citations, PDF, and TeX endpoints
    runs = client.get("/api/runs").json()["runs"]
    assert any(r["run_id"] == "web_byod_demo" for r in runs)

    detail = client.get("/api/runs/web_byod_demo").json()
    assert detail["manifest"]["overall_status"] == "PUBLISHABLE"
    assert len(detail["chapters"]) == 8
    assert detail["has_pdf"] is True

    cits = client.get("/api/runs/web_byod_demo/citations").json()["citations"]
    assert any(k.startswith("CIT:BYOD_HOSTEL_MANUAL") for k in cits)

    pdf_res = client.get("/api/runs/web_byod_demo/pdf")
    assert pdf_res.status_code == 200
    assert pdf_res.headers["content-type"].startswith("application/pdf")
    assert pdf_res.content.startswith(b"%PDF")

    tex_res = client.get("/api/runs/web_byod_demo/tex")
    assert tex_res.status_code == 200
    assert r"\documentclass" in tex_res.text


def test_web_api_signoff_gate_enforced_and_invalid_run_rejected(
    isolated_env: SOPConfig,
    tmp_path: Path,
) -> None:
    client = _make_client(isolated_env, tmp_path)

    # Path traversal / bad run name rejected
    bad_launch = client.post(
        "/api/runs/launch",
        data={"action": "run", "run_id": "../evil", "provider": "mock"},
    )
    assert bad_launch.status_code == 400

    # Blocked run refuses sign-off
    blocked_cfg = SOPConfig(
        provider="mock",
        output_dir=isolated_env.output_dir,
        run_id="web_blocked_run",
        knowledge_base_dir=isolated_env.knowledge_base_dir,
        static_dir=isolated_env.static_dir,
        fault_scenario="placeholder",
    )
    SOPPipelineRunner(
        blocked_cfg,
        provider=FaultInjectingMockProvider(fault_scenario="placeholder"),
    ).execute(mode="run")

    res_blocked = client.post(
        "/api/runs/web_blocked_run/signoff",
        json={
            "reviewer_name": "Dr. A. Rao",
            "reviewer_role": "Counsellor",
            "decision": "APPROVED",
            "notes": "",
            "checklist_confirmed": True,
        },
    )
    assert res_blocked.status_code == 400
    assert "BLOCKED" in res_blocked.json()["detail"]

    # Publishable run accepts sign-off and records human_signoff.json
    ok_cfg = SOPConfig(
        provider="mock",
        output_dir=isolated_env.output_dir,
        run_id="web_ok_run",
        knowledge_base_dir=isolated_env.knowledge_base_dir,
        static_dir=isolated_env.static_dir,
    )
    SOPPipelineRunner(ok_cfg).execute(mode="run")

    res_ok = client.post(
        "/api/runs/web_ok_run/signoff",
        json={
            "reviewer_name": "Dr. A. Rao",
            "reviewer_role": "Chief Counsellor",
            "decision": "APPROVED",
            "notes": "Verified campus contacts.",
            "checklist_confirmed": True,
        },
    )
    assert res_ok.status_code == 200
    assert res_ok.json()["human_approved_by"] == "Dr. A. Rao (Chief Counsellor)"
    assert json.loads((ok_cfg.run_dir / "human_signoff.json").read_text(encoding="utf-8"))["decision"] == "APPROVED"


def test_web_api_signup_login_session_and_logout(isolated_env: SOPConfig, tmp_path: Path) -> None:
    client = _make_client(isolated_env, tmp_path)

    me_initial = client.get("/api/auth/me").json()
    assert me_initial == {"authenticated": False, "user": None}

    # Sign up new user -> sets session cookie cleanly
    signup_res = client.post(
        "/api/auth/signup",
        json={
            "full_name": "Dr. Meera Nair",
            "email": "meera@campus.edu",
            "institution": "RGUKT Nuzvid",
            "role": "Campus Counsellor",
            "password": "SafePassword123!",
        },
    )
    assert signup_res.status_code == 200
    assert signup_res.json()["authenticated"] is True
    assert signup_res.json()["user"]["email"] == "meera@campus.edu"

    # Duplicate email rejected (409)
    dup_res = client.post(
        "/api/auth/signup",
        json={
            "full_name": "Duplicate",
            "email": "MEERA@campus.edu",
            "institution": "RGUKT",
            "role": "Warden",
            "password": "SafePassword123!",
        },
    )
    assert dup_res.status_code == 409

    # Session persists via cookie
    me_logged_in = client.get("/api/auth/me").json()
    assert me_logged_in["authenticated"] is True
    assert me_logged_in["user"]["full_name"] == "Dr. Meera Nair"

    # Logout clears session
    out_res = client.post("/api/auth/logout")
    assert out_res.status_code == 200
    assert client.get("/api/auth/me").json() == {"authenticated": False, "user": None}

    # Wrong password returns 401
    bad_login = client.post(
        "/api/auth/login",
        json={"email": "meera@campus.edu", "password": "WrongPassword"},
    )
    assert bad_login.status_code == 401

    # Valid login succeeds
    ok_login = client.post(
        "/api/auth/login",
        json={"email": "meera@campus.edu", "password": "SafePassword123!"},
    )
    assert ok_login.status_code == 200
    assert ok_login.json()["user"]["role"] == "Campus Counsellor"


def test_web_api_delete_playbook_removes_artifacts(isolated_env: SOPConfig, tmp_path: Path) -> None:
    client = _make_client(isolated_env, tmp_path)
    cfg = SOPConfig(
        provider="mock",
        output_dir=isolated_env.output_dir,
        run_id="to_delete_run",
        knowledge_base_dir=isolated_env.knowledge_base_dir,
        static_dir=isolated_env.static_dir,
    )
    SOPPipelineRunner(cfg).execute(mode="run")
    assert any(r["run_id"] == "to_delete_run" for r in client.get("/api/runs").json()["runs"])

    del_res = client.delete("/api/runs/to_delete_run")
    assert del_res.status_code == 200
    assert del_res.json() == {"deleted": True, "run_id": "to_delete_run"}
    assert not cfg.run_dir.exists()
    assert not any(r["run_id"] == "to_delete_run" for r in client.get("/api/runs").json()["runs"])

    # Repeat delete returns 404
    assert client.delete("/api/runs/to_delete_run").status_code == 404

