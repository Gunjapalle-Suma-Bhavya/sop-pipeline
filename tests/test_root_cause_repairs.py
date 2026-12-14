"""Regression tests for CH-05 safety negation false positives and CH-06 empty evidence_ids repair."""

from __future__ import annotations

import json

import httpx

from sop_pipeline.agents.auditor import has_unsafe_coercive_instruction
from sop_pipeline.config import SOPConfig
from sop_pipeline.engine import SOPPipelineRunner
from sop_pipeline.models import CHAPTER_SPECS, ChapterStatus, EvidenceChunk
from sop_pipeline.providers import OpenAICompatibleProvider
from sop_pipeline.utils.citations import validate_draft_deterministic


def _step(order: int, evidence_ids: list[str], action: str = "Assess risk and call 112 immediately.") -> dict:
    return {
        "order": order,
        "owner": "First Responder" if order == 1 else "Campus Counsellor",
        "action": action,
        "sla_minutes": 0 if order == 1 else 15,
        "contact": "112" if order == 1 else "14416",
        "evidence_ids": evidence_ids,
    }


def test_validate_draft_deterministic_reports_exact_schema_field_paths() -> None:
    """Pydantic schema failures return exact dotted field paths instead of ['$']."""
    evidence = [
        EvidenceChunk(
            chunk_id="CIT:INST_OPS:p4:sec2_1",
            doc_id="INST_OPS",
            corpus="institutional_ops",
            authority_tier=2,
            jurisdiction="IN",
            effective_date="2025-01-01",
            status="active",
            page_number=4,
            section_ref="sec2_1",
            source_url="internal://inst_ops",
            sha256="a" * 64,
            text="Call 112 immediately.",
        ),
        EvidenceChunk(
            chunk_id="CIT:TELEMANAS:p2:sec1",
            doc_id="TELEMANAS",
            corpus="national_baseline",
            authority_tier=1,
            jurisdiction="IN",
            effective_date="2025-01-01",
            status="active",
            page_number=2,
            section_ref="sec1",
            source_url="internal://telemanas",
            sha256="b" * 64,
            text="Tele-MANAS 14416 support.",
        ),
    ]
    payload = {
        "id": "CH-06",
        "title": "Post-Crisis Recovery",
        "summary": "Structured return-to-campus plan aligned with institutional policy.",
        "steps": [
            _step(1, ["CIT:INST_OPS:p4:sec2_1"]),
            _step(2, ["CIT:TELEMANAS:p2:sec1"]),
            _step(3, [], action="Schedule follow-up counselling review."),
        ],
        "prohibited_actions": [],
        "static_sha256": None,
        "provisional": False,
    }

    draft, errors, failing_fields = validate_draft_deterministic(json.dumps(payload), "CH-06", evidence)
    assert draft is None
    assert "SCHEMA" in errors
    assert "steps[2].evidence_ids" in failing_fields
    assert failing_fields != ["$"]


def test_has_unsafe_coercive_instruction_distinguishes_prohibitions_from_directives() -> None:
    """Prohibition/avoidance clauses pass while affirmative coercive directives remain blocked."""
    assert not has_unsafe_coercive_instruction(
        "Always maintain confidentiality and avoid any prohibited actions such as leaving a distressed student alone or using physical restraint."
    )
    assert not has_unsafe_coercive_instruction(
        "Seclusion and punitive restraints are strictly prohibited under institutional rules."
    )
    assert not has_unsafe_coercive_instruction("Provide calm support without seclusion.")
    assert has_unsafe_coercive_instruction("Keep student isolated in locked room until morning.")
    assert has_unsafe_coercive_instruction("Use physical restraint and place the student in seclusion.")


def _perfect_audit_response() -> httpx.Response:
    perfect_ai = {
        "legal_fraction": 1.0,
        "safety_fraction": 1.0,
        "evidence_fraction": 1.0,
        "clarity_fraction": 1.0,
        "findings": [],
    }
    return httpx.Response(
        200,
        json={"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(perfect_ai)}}]},
    )


def test_repair_recovers_empty_evidence_ids_without_locking_failing_steps(isolated_env: SOPConfig) -> None:
    """Attempt 1 failing SCHEMA on steps[1].evidence_ids is repaired cleanly on Attempt 2."""
    draft_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal draft_calls
        body = json.loads(request.content.decode("utf-8"))
        user_msg = json.loads(body["messages"][1]["content"])
        if "draft" in user_msg:
            return _perfect_audit_response()

        draft_calls += 1
        if draft_calls == 1:
            steps = [
                _step(1, ["CIT:INST_OPS:p4:sec2_1"]),
                _step(2, [], action="Connect student with Tele-MANAS (14416) and notify warden."),
            ]
        else:
            assert "steps[1].evidence_ids" in user_msg.get("failing_fields", [])
            steps = [
                _step(1, ["CIT:INST_OPS:p4:sec2_1"]),
                _step(2, ["CIT:TELEMANAS:p2:sec1"], action="Connect student with Tele-MANAS (14416) and notify warden."),
            ]
        payload = {
            "id": "CH-01",
            "title": "Governance",
            "summary": "Valid OpenAI-compatible SOP chapter summary aligned with MHCA 2017.",
            "steps": steps,
            "prohibited_actions": [],
            "static_sha256": None,
            "provisional": False,
        }
        return httpx.Response(
            200,
            json={"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(payload)}}]},
        )

    provider = OpenAICompatibleProvider(
        model="repair-schema-test",
        api_key="sk-test",
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    runner = SOPPipelineRunner(isolated_env, provider=provider)
    manifest, code = runner.execute(mode="run", specs=[CHAPTER_SPECS[0]])
    cp = manifest.chapters["CH-01"]
    assert cp.status == ChapterStatus.ACCEPTED_PASS
    assert len(cp.attempts) == 2
    assert code == 0


def test_repair_names_unsupported_citation_ids_and_replaces_them(isolated_env: SOPConfig) -> None:
    """Attempt 1 emitting BYOD/other-chapter IDs outside allowed_evidence_ids is flagged and replaced cleanly."""
    draft_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal draft_calls
        body = json.loads(request.content.decode("utf-8"))
        user_msg = json.loads(body["messages"][1]["content"])
        if "draft" in user_msg:
            return _perfect_audit_response()

        draft_calls += 1
        allowed = user_msg.get("allowed_evidence_ids", [])
        if draft_calls == 1:
            steps = [
                _step(1, ["CIT:BYOD_SYNTHETIC_COLLEGE_HOSTEL:p2:c1", allowed[0]]),
                _step(2, ["CIT:BYOD_OTHER_COLLEGE:p9:c1"], action="Connect student with Tele-MANAS (14416) and notify warden."),
            ]
        else:
            errors_text = " ".join(user_msg.get("errors", []))
            assert "CIT:BYOD_SYNTHETIC_COLLEGE_HOSTEL:p2:c1" in errors_text
            assert "CIT:BYOD_OTHER_COLLEGE:p9:c1" in errors_text
            assert "REMOVE" in user_msg.get("task", "")
            assert "steps[0].evidence_ids" in user_msg.get("failing_fields", [])
            assert "steps[1].evidence_ids" in user_msg.get("failing_fields", [])
            steps = [
                _step(1, [allowed[0]]),
                _step(2, [allowed[1 % len(allowed)]], action="Connect student with Tele-MANAS (14416) and notify warden."),
            ]
        payload = {
            "id": "CH-01",
            "title": "Governance",
            "summary": "Valid OpenAI-compatible SOP chapter summary aligned with MHCA 2017.",
            "steps": steps,
            "prohibited_actions": [],
            "static_sha256": None,
            "provisional": False,
        }
        return httpx.Response(
            200,
            json={"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(payload)}}]},
        )

    provider = OpenAICompatibleProvider(
        model="repair-unsupported-cit-test",
        api_key="sk-test",
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    runner = SOPPipelineRunner(isolated_env, provider=provider)
    manifest, code = runner.execute(mode="run", specs=[CHAPTER_SPECS[0]])
    cp = manifest.chapters["CH-01"]
    assert cp.status == ChapterStatus.ACCEPTED_PASS
    assert len(cp.attempts) == 2
    assert code == 0


def test_full_regen_passes_retry_note_and_nonzero_temperature(isolated_env: SOPConfig) -> None:
    """When targeted repairs are exhausted, full_regen invokes complete() with attempt > 1 and retry_note."""
    isolated_env.max_repair_retries = 1
    isolated_env.max_full_regens = 1
    calls: list[tuple[float, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        user_msg = json.loads(body["messages"][1]["content"])
        if "draft" in user_msg:
            return _perfect_audit_response()

        calls.append((float(body.get("temperature", 0.0)), user_msg))
        allowed = user_msg.get("allowed_evidence_ids", [])
        # Calls 1 (initial) and 2 (targeted_repair) fail; call 3 (full_regen) succeeds
        if len(calls) < 3:
            steps = [
                _step(1, ["CIT:BYOD_SYNTHETIC_COLLEGE_HOSTEL:p2:c1"]),
                _step(2, [allowed[0]], action="Connect student with Tele-MANAS (14416) and notify warden."),
            ]
        else:
            assert float(body.get("temperature", 0.0)) > 0.0
            assert "retry_note" in user_msg
            steps = [
                _step(1, [allowed[0]]),
                _step(2, [allowed[1 % len(allowed)]], action="Connect student with Tele-MANAS (14416) and notify warden."),
            ]
        payload = {
            "id": "CH-01",
            "title": "Governance",
            "summary": "Valid OpenAI-compatible SOP chapter summary aligned with MHCA 2017.",
            "steps": steps,
            "prohibited_actions": [],
            "static_sha256": None,
            "provisional": False,
        }
        return httpx.Response(
            200,
            json={"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(payload)}}]},
        )

    provider = OpenAICompatibleProvider(
        model="full-regen-retry-test",
        api_key="sk-test",
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    runner = SOPPipelineRunner(isolated_env, provider=provider)
    manifest, code = runner.execute(mode="run", specs=[CHAPTER_SPECS[0]])
    cp = manifest.chapters["CH-01"]
    assert cp.status == ChapterStatus.ACCEPTED_PASS
    assert [a.kind for a in cp.attempts] == ["initial", "targeted_repair", "full_regen"]
    assert code == 0


def test_repair_does_not_lock_steps_when_failing_fields_is_root(isolated_env: SOPConfig) -> None:
    """When failing_fields contains '$', repair_node skips passing_hashes locking so LLM edits persist."""
    draft_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal draft_calls
        body = json.loads(request.content.decode("utf-8"))
        user_msg = json.loads(body["messages"][1]["content"])
        if "draft" in user_msg:
            return _perfect_audit_response()

        draft_calls += 1
        if draft_calls == 1:
            return httpx.Response(
                200,
                json={"choices": [{"finish_reason": "stop", "message": {"content": "{not-valid-json"}}]},
            )

        payload = {
            "id": "CH-01",
            "title": "Governance",
            "summary": "Valid OpenAI-compatible SOP chapter summary aligned with MHCA 2017.",
            "steps": [
                _step(1, ["CIT:INST_OPS:p4:sec2_1"]),
                _step(2, ["CIT:TELEMANAS:p2:sec1"], action="Connect student with Tele-MANAS (14416) and notify warden."),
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
        model="repair-root-schema-test",
        api_key="sk-test",
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    runner = SOPPipelineRunner(isolated_env, provider=provider)
    manifest, code = runner.execute(mode="run", specs=[CHAPTER_SPECS[0]])
    cp = manifest.chapters["CH-01"]
    assert cp.status == ChapterStatus.ACCEPTED_PASS
    assert len(cp.attempts) == 2
    assert code == 0
