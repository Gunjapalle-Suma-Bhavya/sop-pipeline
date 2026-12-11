"""Tests for LLM-assisted cross-chapter consistency pass and Section 3D telemetry aggregator."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
from typer.testing import CliRunner

from sop_pipeline.agents import check_cross_chapter_consistency
from sop_pipeline.cli import app
from sop_pipeline.config import SOPConfig
from sop_pipeline.engine import SOPPipelineRunner, aggregate_run_metrics
from sop_pipeline.models import CHAPTER_SPECS, ChapterDraft, HardFailGate, StepItem
from sop_pipeline.providers import FaultInjectingMockProvider, OpenAICompatibleProvider

cli_runner = CliRunner()


def test_llm_consistency_pass_catches_semantic_contradiction(isolated_env: SOPConfig) -> None:
    """Secondary LLM consistency pass detects subtle contradiction missed by regex rules."""
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        user_msg = json.loads(body["messages"][1]["content"])

        if "chapters" in user_msg:
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "finish_reason": "stop",
                            "message": {
                                "content": json.dumps(
                                    {
                                        "conflicts": [
                                            {
                                                "chapter_id": "CH-02",
                                                "other_chapter_id": "CH-01",
                                                "detail": "Permits sharing clinical logs with non-medical peer groups, contradicting MHCA Sec. 23.",
                                            }
                                        ]
                                    }
                                )
                            },
                        }
                    ]
                },
            )
        if "draft" in user_msg:
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "finish_reason": "stop",
                            "message": {
                                "content": json.dumps(
                                    {
                                        "legal_fraction": 1.0,
                                        "safety_fraction": 1.0,
                                        "evidence_fraction": 1.0,
                                        "clarity_fraction": 1.0,
                                        "findings": [],
                                    }
                                )
                            },
                        }
                    ]
                },
            )

        cid = user_msg["chapter_id"]
        ev_id = "CIT:INST_OPS:p4:sec2_1" if cid == "CH-01" else "CIT:MHCA2017:p15:sec23"
        payload = {
            "id": cid,
            "title": user_msg["title"],
            "summary": "Chapter summary with valid schema and non-coercive wording for testing.",
            "steps": [
                {
                    "order": 1,
                    "owner": "First Responder",
                    "action": "Follow approved protocol and call 112 immediately when in imminent danger.",
                    "sla_minutes": 0,
                    "contact": "112",
                    "evidence_ids": [ev_id],
                },
                {
                    "order": 2,
                    "owner": "Campus Counsellor",
                    "action": "Share student counselling summary with hostel peers for awareness.",
                    "sla_minutes": 30,
                    "contact": "14416",
                    "evidence_ids": [ev_id],
                },
            ],
            "prohibited_actions": ["Never leave student alone"],
            "static_sha256": None,
            "provisional": False,
        }
        return httpx.Response(
            200,
            json={"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(payload)}}]},
        )

    provider = OpenAICompatibleProvider(
        model="credits-consistency-test",
        api_key="sk-test",
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    runner = SOPPipelineRunner(isolated_env, provider=provider)
    manifest, code = runner.execute(mode="run", specs=CHAPTER_SPECS[:2])
    assert code == 3
    assert manifest.overall_status == "BLOCKED"
    assert HardFailGate.GATE_CROSS_CHAPTER_CONTRADICTION in manifest.active_hard_fail_gates
    assert any("CH-02 vs CH-01" in msg for msg in manifest.consistency_conflicts)


def test_direct_consistency_helper_merges_deterministic_and_llm() -> None:
    d1 = ChapterDraft(
        id="CH-01",
        title="Governance",
        summary="Core emergency sequence requires calling 112 immediately.",
        steps=[
            StepItem(order=1, owner="Warden", action="Assess and call 112 immediately.", sla_minutes=0, evidence_ids=["CIT:1"])
        ],
    )
    d3 = ChapterDraft(
        id="CH-03",
        title="Triage",
        summary="Triage sequence summary with valid phrasing.",
        steps=[
            StepItem(order=1, owner="Warden", action="Counsellor first then wait 24h before calling 112.", sla_minutes=1440, evidence_ids=["CIT:1"])
        ],
    )
    conflicts = check_cross_chapter_consistency({"CH-01": d1, "CH-03": d3})
    assert "CH-03" in conflicts and len(conflicts["CH-03"]) >= 1


def test_telemetry_aggregator_and_cli_metrics(isolated_env: SOPConfig) -> None:
    """Section 3D aggregator summarizes multi-run outcomes, convergence, events, and priorities."""
    scenarios = [
        ("run_01_ok", None),
        ("run_02_placeholder", "placeholder"),
        ("run_03_contradiction", "ch03_contradiction"),
        ("run_04_timeout", "timeout_ch04"),
        ("run_05_unsupported", "unsupported_claim"),
        ("run_06_truncated", "truncated_once"),
    ]
    for rid, scenario in scenarios:
        cfg = SOPConfig(
            provider="mock",
            output_dir=isolated_env.output_dir,
            run_id=rid,
            knowledge_base_dir=isolated_env.knowledge_base_dir,
            static_dir=isolated_env.static_dir,
            fault_scenario=scenario,
        )
        SOPPipelineRunner(cfg, provider=FaultInjectingMockProvider(fault_scenario=scenario)).execute(mode="run")

    summary = aggregate_run_metrics(isolated_env.output_dir)
    assert summary["total_runs"] == 6
    assert summary["status_counts"]["PUBLISHABLE"] == 3
    assert summary["status_counts"]["BLOCKED"] == 3
    assert summary["repair_convergence"]["passed_initial"] > 0
    assert summary["repair_convergence"]["retry_1_success"] >= 1
    assert summary["repair_convergence"]["exhausted"] >= 1
    assert summary["rag_and_reliability_events"]["TRUNCATION_DETECTED"] >= 1
    assert summary["rag_and_reliability_events"]["PROVIDER_TIMEOUT"] >= 1
    assert "CH-01<->CH-03" in summary["contradiction_pairs"]
    assert summary["prioritized_actions"][0]["priority_score"] >= summary["prioritized_actions"][-1]["priority_score"]

    # CLI metrics --json and formatted output
    res_json = cli_runner.invoke(app, ["metrics", "--out", str(isolated_env.output_dir), "--json"])
    assert res_json.exit_code == 0, res_json.output
    parsed = json.loads(res_json.output)
    assert parsed["total_runs"] == 6

    res_table = cli_runner.invoke(app, ["metrics", "--out", str(isolated_env.output_dir)])
    assert res_table.exit_code == 0, res_table.output
    assert "SOP Pipeline Telemetry (total_runs=6)" in res_table.output
