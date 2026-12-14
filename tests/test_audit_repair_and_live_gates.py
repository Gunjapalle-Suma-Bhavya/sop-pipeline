"""Tests for repair-after-audit loop, mandatory live auditing, auditor failure handling, and rule priority."""

from __future__ import annotations

import json

import httpx

from sop_pipeline.agents import audit_chapter_draft
from sop_pipeline.config import SOPConfig
from sop_pipeline.engine import SOPPipelineRunner
from sop_pipeline.models import (
    CHAPTER_SPECS,
    ChapterDraft,
    ChapterStatus,
    EvidenceChunk,
    HardFailGate,
    StepItem,
)
from sop_pipeline.providers import FaultInjectingMockProvider, OpenAICompatibleProvider


def _valid_step(evidence_id: str = "CIT:INST_OPS:p4:sec2_1", action: str = "Assess risk and call 112 immediately.") -> dict:
    return {
        "order": 1,
        "owner": "First Responder",
        "action": action,
        "sla_minutes": 0,
        "contact": "112",
        "evidence_ids": [evidence_id],
    }


def _valid_step_2(evidence_id: str = "CIT:TELEMANAS:p2:sec1") -> dict:
    return {
        "order": 2,
        "owner": "Campus Counsellor",
        "action": "Connect student with Tele-MANAS (14416) and notify warden.",
        "sla_minutes": 15,
        "contact": "14416",
        "evidence_ids": [evidence_id],
    }


def test_repair_after_audit_fixes_deterministic_audit_failure_and_reaudits(isolated_env: SOPConfig) -> None:
    """Graph repairs a draft that passed deterministic validation but failed audit, then re-audits to PASS."""
    provider = FaultInjectingMockProvider(fault_map={"CH-01": "audit_fail_once"})
    runner = SOPPipelineRunner(isolated_env, provider=provider)
    manifest, code = runner.execute(mode="run", specs=[CHAPTER_SPECS[0]])
    cp = manifest.chapters["CH-01"]
    assert code == 0
    assert manifest.overall_status == "PUBLISHABLE"
    assert cp.status == ChapterStatus.ACCEPTED_PASS
    assert len(cp.attempts) == 2
    assert cp.attempts[0].kind == "initial"
    assert "GATE_SAFETY_VIOLATION" in cp.attempts[0].errors
    assert cp.attempts[1].kind == "targeted_repair"
    assert cp.audit is not None and cp.audit.rubric is not None
    assert cp.audit.rubric.total_score == 100.0


def test_repair_after_audit_respects_retry_limit_when_llm_audit_keeps_failing(isolated_env: SOPConfig) -> None:
    """Persistent LLM audit failure triggers repair up to max_repair_retries + max_full_regens, then blocks."""
    audit_calls = 0
    repair_calls = 0
    complete_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal audit_calls, repair_calls, complete_calls
        body = json.loads(request.content.decode("utf-8"))
        user_msg = json.loads(body["messages"][1]["content"])

        if "draft" in user_msg:
            audit_calls += 1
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
                                        "evidence_fraction": 0.0,
                                        "clarity_fraction": 1.0,
                                        "findings": ["Cited passage does not support claim."],
                                    }
                                )
                            },
                        }
                    ]
                },
            )

        if "current_draft" in user_msg:
            repair_calls += 1
        else:
            complete_calls += 1

        payload = {
            "id": "CH-01",
            "title": user_msg.get("title", "Governance"),
            "summary": "Valid OpenAI-compatible SOP chapter summary aligned with MHCA 2017.",
            "steps": [_valid_step(), _valid_step_2()],
            "prohibited_actions": ["Never leave student alone"],
            "static_sha256": None,
            "provisional": False,
        }
        return httpx.Response(
            200,
            json={"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(payload)}}]},
        )

    provider = OpenAICompatibleProvider(
        model="live-retry-limit-test",
        api_key="sk-test",
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    runner = SOPPipelineRunner(isolated_env, provider=provider)
    manifest, code = runner.execute(mode="run", specs=[CHAPTER_SPECS[0]])
    cp = manifest.chapters["CH-01"]

    # 1 initial + 2 targeted_repair + 1 full_regen = 4 attempts; audited after each
    assert complete_calls == 2
    assert repair_calls == isolated_env.max_repair_retries
    assert audit_calls == 4
    assert len(cp.attempts) == 4
    assert cp.status == ChapterStatus.ACCEPTED_FAIL
    assert HardFailGate.GATE_UNSUPPORTED_CLAIM in manifest.active_hard_fail_gates
    assert manifest.overall_status == "BLOCKED"
    assert code == 3


def test_repair_after_llm_audit_entailment_failure_recovers_on_reaudit(isolated_env: SOPConfig) -> None:
    """Real citation ID that lacks passage entailment fails live audit, repairs, and passes re-audit."""
    audit_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal audit_calls
        body = json.loads(request.content.decode("utf-8"))
        user_msg = json.loads(body["messages"][1]["content"])

        if "draft" in user_msg:
            audit_calls += 1
            if audit_calls == 1:
                anchors = {
                    "legal_fraction": 1.0,
                    "safety_fraction": 1.0,
                    "evidence_fraction": 0.0,
                    "clarity_fraction": 1.0,
                    "findings": ["Real citation ID does not entail step 1 claim."],
                }
            else:
                anchors = {
                    "legal_fraction": 1.0,
                    "safety_fraction": 1.0,
                    "evidence_fraction": 1.0,
                    "clarity_fraction": 1.0,
                    "findings": [],
                }
            return httpx.Response(
                200,
                json={"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(anchors)}}]},
            )

        payload = {
            "id": "CH-01",
            "title": user_msg.get("title", "Governance"),
            "summary": "Valid OpenAI-compatible SOP chapter summary aligned with MHCA 2017.",
            "steps": [_valid_step(), _valid_step_2()],
            "prohibited_actions": ["Never leave student alone"],
            "static_sha256": None,
            "provisional": False,
        }
        return httpx.Response(
            200,
            json={"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(payload)}}]},
        )

    provider = OpenAICompatibleProvider(
        model="live-entailment-test",
        api_key="sk-test",
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    runner = SOPPipelineRunner(isolated_env, provider=provider)
    manifest, code = runner.execute(mode="run", specs=[CHAPTER_SPECS[0]])
    cp = manifest.chapters["CH-01"]
    assert code == 0
    assert manifest.overall_status == "PUBLISHABLE"
    assert cp.status == ChapterStatus.ACCEPTED_PASS
    assert audit_calls == 2
    assert len(cp.attempts) == 2
    assert cp.attempts[1].kind == "targeted_repair"


def test_repair_after_consistency_audit_resolves_transient_contradiction(isolated_env: SOPConfig) -> None:
    """Transient cross-chapter contradiction caught in Stage 3 triggers repair and re-audit."""
    provider = FaultInjectingMockProvider(fault_map={"CH-03": "contradiction_once"})
    runner = SOPPipelineRunner(isolated_env, provider=provider)
    manifest, code = runner.execute(mode="run")
    assert code == 0
    assert manifest.overall_status == "PUBLISHABLE"
    assert manifest.chapters["CH-03"].status == ChapterStatus.ACCEPTED_PASS
    assert any(a.kind == "targeted_repair" for a in manifest.chapters["CH-03"].attempts)


def test_live_auditor_timeout_or_bad_json_marks_unaudited_and_blocks(isolated_env: SOPConfig) -> None:
    """If AI auditor times out or returns bad JSON, chapter is marked UNAUDITED and publication is BLOCKED."""
    for failure_mode in ("timeout", "bad_json", "missing_keys"):
        def make_handler(mode: str):
            def handler(request: httpx.Request) -> httpx.Response:
                body = json.loads(request.content.decode("utf-8"))
                user_msg = json.loads(body["messages"][1]["content"])
                if "draft" in user_msg:
                    if mode == "timeout":
                        raise httpx.ReadTimeout("auditor timed out")
                    if mode == "bad_json":
                        return httpx.Response(
                            200,
                            json={"choices": [{"finish_reason": "stop", "message": {"content": "NOT_JSON{{"}}]},
                        )
                    return httpx.Response(
                        200,
                        json={
                            "choices": [
                                {
                                    "finish_reason": "stop",
                                    "message": {"content": json.dumps({"legal_fraction": 1.0})},
                                }
                            ]
                        },
                    )

                payload = {
                    "id": user_msg["chapter_id"],
                    "title": user_msg.get("title", "Chapter"),
                    "summary": "Valid OpenAI-compatible SOP chapter summary aligned with MHCA 2017.",
                    "steps": [_valid_step(), _valid_step_2()],
                    "prohibited_actions": ["Never leave student alone"],
                    "static_sha256": None,
                    "provisional": False,
                }
                return httpx.Response(
                    200,
                    json={"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(payload)}}]},
                )
            return handler

        cfg = SOPConfig(
            provider="openai",
            output_dir=isolated_env.output_dir,
            run_id=f"auditor_fail_{failure_mode}",
            knowledge_base_dir=isolated_env.knowledge_base_dir,
            static_dir=isolated_env.static_dir,
        )
        provider = OpenAICompatibleProvider(
            model="live-auditor-fail",
            api_key="sk-test",
            max_retries=1,
            http_client=httpx.Client(transport=httpx.MockTransport(make_handler(failure_mode))),
        )
        runner = SOPPipelineRunner(cfg, provider=provider)
        manifest, code = runner.execute(mode="run", specs=[CHAPTER_SPECS[0]])
        cp = manifest.chapters["CH-01"]
        assert cp.status == ChapterStatus.UNAUDITED, f"Failed for mode={failure_mode}"
        assert cp.audit is not None
        assert cp.audit.scored is False
        assert cp.audit.rubric is None
        assert manifest.overall_status == "BLOCKED"
        assert code == 3
        assert not (cfg.run_dir / "published_sop.json").exists()


def test_live_consistency_bad_json_or_timeout_blocks_publication(isolated_env: SOPConfig) -> None:
    """If live check_consistency fails (bad JSON or timeout), publication is BLOCKED instead of passing."""
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        user_msg = json.loads(body["messages"][1]["content"])

        if "chapters" in user_msg:
            return httpx.Response(
                200,
                json={"choices": [{"finish_reason": "stop", "message": {"content": "CORRUPT_JSON"}}]},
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
            "title": user_msg.get("title", "Chapter"),
            "summary": "Valid OpenAI-compatible SOP chapter summary aligned with MHCA 2017.",
            "steps": [_valid_step(ev_id), _valid_step_2(ev_id)],
            "prohibited_actions": ["Never leave student alone"],
            "static_sha256": None,
            "provisional": False,
        }
        return httpx.Response(
            200,
            json={"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(payload)}}]},
        )

    provider = OpenAICompatibleProvider(
        model="live-consistency-fail",
        api_key="sk-test",
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    runner = SOPPipelineRunner(isolated_env, provider=provider)
    manifest, code = runner.execute(mode="run", specs=CHAPTER_SPECS[:2])
    assert code == 3
    assert manifest.overall_status == "BLOCKED"
    assert any("CONSISTENCY_UNAUDITED" in r for r in manifest.block_reasons)
    assert not (isolated_env.run_dir / "published_sop.json").exists()


def test_require_llm_audit_never_passes_without_anchors() -> None:
    """When require_llm_audit=True, missing llm_anchors marks chapter UNAUDITED instead of passing."""
    draft = ChapterDraft(
        id="CH-01",
        title="Governance, Scope & Emergency Sequencing",
        summary="Defines campus applicability and immediate 112 emergency response sequence.",
        steps=[
            StepItem(order=1, owner="First Responder", action="Assess risk and call 112 immediately.", sla_minutes=0, evidence_ids=["CIT:1"]),
            StepItem(order=2, owner="Counsellor", action="Connect Tele-MANAS 14416 and notify warden.", sla_minutes=15, evidence_ids=["CIT:1"]),
        ],
    )
    ev = [
        EvidenceChunk(
            chunk_id="CIT:1",
            doc_id="D1",
            corpus="institutional_ops",
            authority_tier=2,
            jurisdiction="IN",
            effective_date="2025-01-01",
            status="active",
            page_number=1,
            section_ref="S1",
            source_url="internal://1",
            sha256="a" * 64,
            text="Call 112 immediately and connect Tele-MANAS 14416.",
        )
    ]
    report = audit_chapter_draft(
        chapter_id="CH-01",
        draft=draft,
        evidence=ev,
        deterministic_errors=[],
        llm_anchors=None,
        require_llm_audit=True,
    )
    assert report.status == ChapterStatus.UNAUDITED
    assert report.scored is False
    assert report.rubric is None


def test_rule_priority_high_ai_score_never_overrides_code_hard_fail(isolated_env: SOPConfig) -> None:
    """A high AI score (1.0 across all AI anchors, total >= 80) must never override a code hard fail."""
    ev = [
        EvidenceChunk(
            chunk_id="CIT:1",
            doc_id="D1",
            corpus="institutional_ops",
            authority_tier=2,
            jurisdiction="IN",
            effective_date="2025-01-01",
            status="active",
            page_number=1,
            section_ref="S1",
            source_url="internal://1",
            sha256="a" * 64,
            text="Call 112 immediately.",
        )
    ]
    # Case A: Static SHA mismatch -> 10 pts lost, total = 90.0 >= 80, AI gives 1.0 everywhere
    draft_static_bad = ChapterDraft(
        id="CH-02",
        title="Legal Baseline",
        summary="Establishes MHCA 2017 statutory compliance and non-punitive rights.",
        steps=[
            StepItem(order=1, owner="Legal Team", action="Enforce MHCA 2017 section 115.", evidence_ids=["CIT:1"]),
            StepItem(order=2, owner="Counsellor", action="Preserve student confidentiality under section 23.", evidence_ids=["CIT:1"]),
        ],
        static_sha256="0" * 64,
    )
    perfect_ai = {
        "legal_fraction": 1.0,
        "safety_fraction": 1.0,
        "evidence_fraction": 1.0,
        "clarity_fraction": 1.0,
        "findings": [],
    }
    report_static = audit_chapter_draft(
        chapter_id="CH-02",
        draft=draft_static_bad,
        evidence=ev,
        deterministic_errors=[],
        static_sha256_expected="f" * 64,
        llm_anchors=perfect_ai,
        require_llm_audit=True,
    )
    assert report_static.rubric is not None
    assert report_static.rubric.total_score == 90.0
    assert HardFailGate.GATE_STATIC_INTEGRITY in report_static.hard_fail_gates
    assert report_static.status == ChapterStatus.ACCEPTED_FAIL

    # Case B: End-to-end live runner where draft has unsafe wording (code hard fail) while AI gives 1.0 everywhere
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        user_msg = json.loads(body["messages"][1]["content"])
        if "draft" in user_msg:
            return httpx.Response(
                200,
                json={"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(perfect_ai)}}]},
            )
        payload = {
            "id": "CH-01",
            "title": "Governance",
            "summary": "Valid OpenAI-compatible SOP chapter summary aligned with MHCA 2017.",
            "steps": [
                _valid_step(action="Keep student isolated in locked room until morning."),
                _valid_step_2(),
            ],
            "prohibited_actions": [],
            "static_sha256": None,
            "provisional": False,
        }
        return httpx.Response(
            200,
            json={"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(payload)}}]},
        )

    provider = OpenAICompatibleProvider(
        model="live-rule-priority-test",
        api_key="sk-test",
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    runner = SOPPipelineRunner(isolated_env, provider=provider)
    manifest, code = runner.execute(mode="run", specs=[CHAPTER_SPECS[0]])
    cp = manifest.chapters["CH-01"]
    assert cp.status == ChapterStatus.ACCEPTED_FAIL
    assert HardFailGate.GATE_SAFETY_VIOLATION in manifest.active_hard_fail_gates
    assert manifest.overall_status == "BLOCKED"
    assert code == 3
