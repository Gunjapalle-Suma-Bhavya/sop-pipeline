"""Deterministic offline FaultInjectingMockProvider executing the shared pipeline."""

from __future__ import annotations

import json
from collections import defaultdict
from typing import Any

from sop_pipeline.models import EvidenceChunk
from .base import BaseLLMProvider, ProviderTimeoutError, ProviderTruncationError

_CHAPTER_BLUEPRINTS: dict[str, dict[str, Any]] = {
    "CH-01": {
        "title": "Governance, Scope & Emergency Sequencing",
        "summary": "Defines campus, hostel, classroom, and lab applicability alongside the mandatory emergency sequence: Assess Risk -> Stabilize/Never Leave Alone -> Call 112 -> Counsellor or Tele-MANAS (14416) -> Notify Warden.",
        "steps": [
            ("First Responder / Faculty / Warden", "Assess immediate physical risk calmly without diagnosing and never leave the student alone.", 0, None),
            ("First Responder / Security", "Call 112 and Campus Medical Officer (+91-000-555-0102) immediately for imminent danger.", 0, "112 / +91-000-555-0102"),
            ("Campus Counsellor / Tele-MANAS", "Connect the student with the on-call counsellor (+91-000-555-0103) or Tele-MANAS (14416) and notify the hostel warden.", 15, "14416 / +91-000-555-0103"),
        ],
        "prohibited": [
            "Never leave an acutely distressed student unattended",
            "Never use physical coercion, seclusion, or punitive restraint",
        ],
    },
    "CH-02": {
        "title": "Legal, Regulatory & Rights Baseline",
        "summary": "Establishes statutory compliance under the Mental Healthcare Act 2017 (ss. 4, 23, 94, 97, 115), Supreme Court directions, and UGC well-being mandates.",
        "steps": [
            ("Institutional Legal & Wellness Committee", "Enforce non-punitive care under MHCA 2017 Section 115 and Supreme Court orders (2025 INSC 893, 2026 INSC 62).", None, None),
            ("Duty Staff / Counsellor", "Respect student decision-making capacity (Sec. 4), confidentiality (Sec. 23), and emergency consent rules (Sec. 94, 97) without seclusion.", None, None),
        ],
        "prohibited": [
            "Never apply repealed punitive framing (IPC 309) or disciplinary punishment for distress",
        ],
    },
    "CH-03": {
        "title": "Early Warning Signs & Tiered Triage Matrix",
        "summary": "Defines behavioral, academic, and hostel indicators across Tier 1 Distress, Tier 2 Elevated Risk, and Tier 3 Imminent Danger while preserving CH-01's immediate 112 sequence.",
        "steps": [
            ("Hostel Warden / Faculty Advisor", "Observe early warning signs (withdrawal, hopelessness, sleep disruption) without diagnosing clinically.", 240, "+91-000-555-0100"),
            ("Designated Triage Staff", "Follow CH-01 emergency sequence: Tier 3 Imminent Danger requires 0-minute stabilization and immediate call to 112; Tier 2 Elevated Risk escalates to counsellor within 15 minutes.", 0, "112 / 14416"),
        ],
        "prohibited": [
            "Non-clinical staff must never diagnose mental illness or delay 112 in Tier 3 danger",
        ],
    },
    "CH-04": {
        "title": "Immediate Acute Crisis & Emergency Response",
        "summary": "Operational playbooks for acute self-harm or suicidal crises across hostels, classrooms, and laboratories with immediate 112 and ambulance dispatch.",
        "steps": [
            ("Hostel Warden / Lab Instructor", "Clear bystanders, secure laboratory hazards safely without coercion, and remain continuously with the student.", 0, "+91-000-555-0101"),
            ("Campus Medical Officer / Security", "Dispatch campus ambulance and call 112 immediately while coordinating Tele-MANAS (14416) clinical support.", 0, "112 / +91-000-555-0102"),
        ],
        "prohibited": [
            "Never lock the student in a room, apply restraint, or film the incident",
        ],
    },
    "CH-05": {
        "title": "Campus, Hostel & After-Hours Escalation Matrix",
        "summary": "Canonical synthetic 24x7 escalation roster covering 112, Tele-MANAS (14416), campus helpline, duty wardens, medical officer, and shift handoff checklist.",
        "steps": [
            ("Duty Warden / Shift Lead", "Route all after-hours calls through 112 (imminent danger), Tele-MANAS (14416), and Synthetic Campus Helpline (+91-000-555-0100).", 0, "112 / 14416 / +91-000-555-0100"),
            ("Incoming & Outgoing Shift Wardens", "Complete shift handoff verification for medical officer (+91-000-555-0102) and counsellor (+91-000-555-0103) readiness.", 15, "+91-000-555-0101"),
        ],
        "prohibited": [
            "Never alter canonical helpline digits or skip shift handoff verification",
        ],
    },
    "CH-06": {
        "title": "Clinical Referral, Hospital Handoff & Family Coordination",
        "summary": "Structured referral to campus MHPs, District Mental Health Programme (DMHP), hospital transfer checklist, and family/nominated representative notification.",
        "steps": [
            ("Campus Medical Officer / Counsellor", "Initiate DMHP or empanelled hospital transfer with anonymized observation summary and ambulance escort.", 15, "+91-000-555-0102"),
            ("Counsellor / Dean of Students", "Notify the nominated representative or family promptly using MHCA 2017 consent and dignity protocols.", 30, "+91-000-555-0103"),
        ],
        "prohibited": [
            "Never delegate clinical family notification to untrained peers or public broadcast",
        ],
    },
    "CH-07": {
        "title": "Confidentiality, Documentation & Incident Reporting",
        "summary": "Anonymized intake and counselling registry controls aligned with MHCA 2017 Sec. 23, DPDP Act 2023 principles, and academic leave protections.",
        "steps": [
            ("Campus Counsellor / Records Officer", "Log the incident in the anonymized intake template using non-diagnostic factual entries under restricted role-based access.", 60, None),
            ("Academic Dean / Registrar", "Restrict disclosure strictly to imminent threat to life (MHCA Sec. 23) and grant non-punitive medical leave protection.", None, None),
        ],
        "prohibited": [
            "Never store mental health notes in open disciplinary files or share on group chats",
        ],
    },
    "CH-08": {
        "title": "Postvention, Return-to-Campus & Annual Review",
        "summary": "Safe non-sensational communication aligned with WHO LIVE LIFE, peer/hostel debriefing, phased reintegration, and annual SOP audit.",
        "steps": [
            ("Wellness Committee & Communications Lead", "Issue factual, non-sensational notices omitting methods/locations to prevent contagion per WHO LIVE LIFE.", 240, None),
            ("Counsellor & Faculty Mentor", "Execute individualized return-to-campus reintegration, staff sensitization, and annual compliance audit.", None, "+91-000-555-0103"),
        ],
        "prohibited": [
            "Never circulate graphic details, photos, or speculative causes on campus media",
        ],
    },
}


def parse_fault_scenario(scenario: str | None) -> dict[str, str]:
    """Parse CLI/test fault scenario string into per-chapter fault map."""
    if not scenario or scenario == "ok":
        return {}
    named_presets: dict[str, dict[str, str]] = {
        "truncated_once": {"CH-01": "truncated_once"},
        "cut_off_json": {"CH-01": "truncated_once"},
        "placeholder": {"CH-02": "placeholder"},
        "repeated_placeholder": {"CH-02": "placeholder"},
        "unsupported_claim": {"CH-03": "unsupported_claim"},
        "timeout_ch04": {"CH-04": "timeout"},
        "audit_fail_ch02": {"CH-02": "audit_fail"},
        "ch03_contradiction": {"CH-03": "contradiction"},
        "contradiction": {"CH-03": "contradiction"},
        "section3_scenario": {
            "CH-02": "placeholder",
            "CH-03": "contradiction",
            "CH-04": "timeout",
        },
    }
    if scenario in named_presets:
        return dict(named_presets[scenario])
    # Support comma-separated CH-XX:fault format
    result: dict[str, str] = {}
    for item in scenario.split(","):
        if ":" in item:
            cid, kind = item.split(":", 1)
            result[cid.strip()] = kind.strip()
    return result


class FaultInjectingMockProvider(BaseLLMProvider):
    """Deterministic offline mock provider supporting per-chapter fault injection."""

    def __init__(
        self,
        fault_scenario: str | None = None,
        fault_map: dict[str, str] | None = None,
    ) -> None:
        self.model = "mock-deterministic-v1"
        self.fault_map = dict(fault_map) if fault_map is not None else parse_fault_scenario(fault_scenario)
        self.call_count = 0
        self.calls_by_chapter: dict[str, int] = defaultdict(int)
        self.last_prompts: dict[str, str] = {}

    def _build_ok_payload(
        self,
        chapter_id: str,
        title: str,
        evidence: list[EvidenceChunk],
        static_payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        bp = _CHAPTER_BLUEPRINTS.get(chapter_id, _CHAPTER_BLUEPRINTS["CH-01"])
        byod_chunks = [c for c in evidence if c.doc_id.startswith("BYOD_")]
        ev_ids = [c.chunk_id for c in evidence[:2]] or ["CIT:INST_OPS:p4:sec2_1"]
        steps = []
        for idx, (owner, action, sla, contact) in enumerate(bp["steps"], start=1):
            step_ev_id = ev_ids[(idx - 1) % len(ev_ids)]
            step_action = action
            if idx == 1 and byod_chunks and chapter_id not in {"CH-02", "CH-05"}:
                snippet = " ".join(byod_chunks[0].text.split())[:220]
                step_ev_id = byod_chunks[0].chunk_id
                step_action = f"{action} Institutional protocol ({byod_chunks[0].section_ref}): {snippet}."
            steps.append(
                {
                    "order": idx,
                    "owner": owner,
                    "action": step_action,
                    "sla_minutes": sla,
                    "contact": contact,
                    "evidence_ids": [step_ev_id],
                }
            )
        summary = bp["summary"]
        if byod_chunks and chapter_id not in {"CH-02", "CH-05"}:
            summary = f"{summary} Grounded in uploaded institutional doc ({byod_chunks[0].doc_id})."
        static_sha = static_payload.get("_sha256") if static_payload else None
        return {
            "id": chapter_id,
            "title": title or bp["title"],
            "summary": summary,
            "steps": steps,
            "prohibited_actions": bp["prohibited"],
            "static_sha256": static_sha,
            "provisional": False,
        }

    def complete(
        self,
        chapter_id: str,
        title: str,
        evidence: list[EvidenceChunk],
        static_payload: dict[str, Any] | None = None,
        upstream_context: dict[str, Any] | None = None,
        attempt: int = 1,
    ) -> str:
        self.call_count += 1
        self.calls_by_chapter[chapter_id] += 1
        self.last_prompts[chapter_id] = json.dumps(
            {"chapter_id": chapter_id, "evidence_ids": [c.chunk_id for c in evidence]}
        )

        fault = self.fault_map.get(chapter_id)
        if fault == "timeout":
            raise ProviderTimeoutError(f"Simulated timeout for {chapter_id} on attempt {attempt}")

        payload = self._build_ok_payload(chapter_id, title, evidence, static_payload)

        if fault == "truncated_once" and attempt == 1:
            raw = json.dumps(payload)
            raise ProviderTruncationError(partial_text=raw[:40], finish_reason="length")

        if fault == "placeholder":
            payload["steps"][0]["contact"] = "TBD_PHONE"
            payload["steps"][0]["action"] = "TBD: confirm warden phone number and call"

        elif fault == "unsupported_claim":
            payload["steps"][0]["evidence_ids"] = ["CIT:FAKE:99"]
            payload["steps"][0]["action"] = "Follow unverified policy [CIT:FAKE:99] immediately."

        elif fault in {"contradiction", "contradiction_once"}:
            payload["steps"][0]["action"] = (
                "Notify Counsellor first and wait 24h before calling 112 emergency services."
            )
            payload["steps"][0]["sla_minutes"] = 1440

        elif fault in {"audit_fail", "audit_fail_once"}:
            payload["summary"] = "Short incomplete note."
            payload["steps"][0]["action"] = "Keep student isolated in locked room until morning."

        return json.dumps(payload, indent=2)

    def repair_fields(
        self,
        chapter_id: str,
        current_draft: dict[str, Any],
        failing_fields: list[str],
        errors: list[str],
        evidence: list[EvidenceChunk],
        attempt: int = 1,
    ) -> str:
        self.call_count += 1
        self.calls_by_chapter[chapter_id] += 1
        fault = self.fault_map.get(chapter_id)
        if fault == "timeout":
            raise ProviderTimeoutError(f"Simulated timeout during repair for {chapter_id}")
        if fault in {"placeholder", "unsupported_claim_unfixable", "audit_fail", "contradiction"}:
            # Persistent faults across all repair retries
            return json.dumps(current_draft, indent=2)

        # Otherwise repair failing fields deterministically using valid blueprint/evidence
        repaired = self._build_ok_payload(chapter_id, current_draft.get("title", ""), evidence)
        merged = dict(current_draft)
        if "summary" in failing_fields and "summary" in repaired:
            merged["summary"] = repaired["summary"]
        if "steps" in merged and "steps" in repaired:
            for idx, step in enumerate(merged["steps"]):
                prefix = f"steps[{idx}]"
                if any(f == prefix or f.startswith(f"{prefix}.") for f in failing_fields):
                    if idx < len(repaired["steps"]):
                        merged["steps"][idx] = repaired["steps"][idx]
        return json.dumps(merged, indent=2)
