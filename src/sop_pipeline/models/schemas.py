"""Strict Pydantic schemas, chapter DAG specifications, and audit/manifest contracts."""

from __future__ import annotations

import re
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

PLACEHOLDER_PATTERN = re.compile(
    r"\b(TBD|TODO|XXX|TBD_PHONE)\b|\{\{.*?\}\}|\[INSERT.*?\]|<[A-Za-z0-9_ -]+>",
    re.IGNORECASE,
)


class StrictModel(BaseModel):
    """Base contract rejecting unknown extra keys."""

    model_config = ConfigDict(extra="forbid")


class HardFailGate(str, Enum):
    """Hard-fail publication gates that force BLOCKED regardless of mean score."""

    GATE_SCHEMA_OR_PLACEHOLDER = "GATE_SCHEMA_OR_PLACEHOLDER"
    GATE_UNSUPPORTED_CLAIM = "GATE_UNSUPPORTED_CLAIM"
    GATE_STATIC_INTEGRITY = "GATE_STATIC_INTEGRITY"
    GATE_CROSS_CHAPTER_CONTRADICTION = "GATE_CROSS_CHAPTER_CONTRADICTION"
    GATE_INCOMPLETE_COVERAGE = "GATE_INCOMPLETE_COVERAGE"
    GATE_SAFETY_VIOLATION = "GATE_SAFETY_VIOLATION"


class ChapterStatus(str, Enum):
    """Lifecycle status of an individual chapter."""

    ACCEPTED_PASS = "ACCEPTED|PASS"
    ACCEPTED_FAIL = "ACCEPTED|FAIL"
    PROVISIONAL = "PROVISIONAL"
    UNAUDITED = "UNAUDITED"
    NOT_GENERATED = "NOT_GENERATED"
    SKIPPED_UPSTREAM_FAILED = "SKIPPED_UPSTREAM_FAILED"
    STATIC_FAIL = "STATIC|FAIL"


class ChapterType(str, Enum):
    """Static vs. dynamic chapter categorization."""

    STATIC = "static"
    DYNAMIC = "dynamic"
    HYBRID = "hybrid"


class ChapterSpec(StrictModel):
    """Definition of one SOP chapter in the 8-chapter DAG."""

    id: str
    title: str
    chapter_type: ChapterType
    dependencies: list[str] = Field(default_factory=list)
    query: str
    required_static_id: str | None = None


CHAPTER_SPECS: list[ChapterSpec] = [
    ChapterSpec(
        id="CH-01",
        title="Governance, Scope & Emergency Sequencing",
        chapter_type=ChapterType.HYBRID,
        dependencies=[],
        query="governance scope hostel classroom lab emergency sequence 112 counsellor tele-manas",
        required_static_id="CH-01",
    ),
    ChapterSpec(
        id="CH-02",
        title="Legal, Regulatory & Rights Baseline",
        chapter_type=ChapterType.STATIC,
        dependencies=[],
        query="Mental Healthcare Act 2017 section 4 23 94 97 115 UGC Supreme Court non-punitive rights",
        required_static_id="CH-02",
    ),
    ChapterSpec(
        id="CH-03",
        title="Early Warning Signs & Tiered Triage Matrix",
        chapter_type=ChapterType.DYNAMIC,
        dependencies=["CH-01", "CH-02"],
        query="warning signs distress elevated risk imminent danger tiered triage SLA staff do not diagnose",
    ),
    ChapterSpec(
        id="CH-04",
        title="Immediate Acute Crisis & Emergency Response",
        chapter_type=ChapterType.DYNAMIC,
        dependencies=["CH-01", "CH-02", "CH-03"],
        query="acute crisis response hostel classroom laboratory never leave alone prohibited restraint 112 ambulance",
    ),
    ChapterSpec(
        id="CH-05",
        title="Campus, Hostel & After-Hours Escalation Matrix",
        chapter_type=ChapterType.STATIC,
        dependencies=["CH-01"],
        query="24x7 campus helpline Tele-MANAS 14416 112 warden medical officer ambulance shift handoff",
        required_static_id="CH-05",
    ),
    ChapterSpec(
        id="CH-06",
        title="Clinical Referral, Hospital Handoff & Family Coordination",
        chapter_type=ChapterType.DYNAMIC,
        dependencies=["CH-02", "CH-04", "CH-05"],
        query="clinical referral DMHP hospital transfer checklist consent family notification nominated representative",
    ),
    ChapterSpec(
        id="CH-07",
        title="Confidentiality, Documentation & Incident Reporting",
        chapter_type=ChapterType.DYNAMIC,
        dependencies=["CH-02", "CH-06"],
        query="confidentiality anonymized counselling logs incident intake restricted access DPDP MHCA section 23",
    ),
    ChapterSpec(
        id="CH-08",
        title="Postvention, Return-to-Campus & Annual Review",
        chapter_type=ChapterType.DYNAMIC,
        dependencies=["CH-01", "CH-06", "CH-07"],
        query="postvention WHO LIVE LIFE safe non-sensational communication reintegration academic leave annual audit",
    ),
]


class EvidenceChunk(StrictModel):
    """Provenance-rich retrieved evidence chunk."""

    chunk_id: str
    doc_id: str
    corpus: str
    authority_tier: int
    jurisdiction: str
    effective_date: str
    status: str
    page_number: int
    section_ref: str
    source_url: str
    sha256: str
    text: str
    score: float = 0.0


class StepItem(StrictModel):
    """Single actionable procedure step inside a chapter."""

    order: int = Field(ge=1)
    owner: str = Field(min_length=2)
    action: str = Field(min_length=5)
    sla_minutes: int | None = Field(default=None, ge=0)
    contact: str | None = None
    evidence_ids: list[str] = Field(min_length=1)

    @field_validator("owner", "action", "contact")
    @classmethod
    def reject_placeholders(cls, value: str | None) -> str | None:
        if value is not None and PLACEHOLDER_PATTERN.search(value):
            raise ValueError(f"Unresolved placeholder detected in field value: {value!r}")
        return value


class ChapterDraft(StrictModel):
    """Strict structured draft produced by generator or static assembly."""

    id: str
    title: str = Field(min_length=3)
    summary: str = Field(min_length=10)
    steps: list[StepItem] = Field(min_length=1)
    prohibited_actions: list[str] = Field(default_factory=list)
    static_sha256: str | None = None
    provisional: bool = False

    @field_validator("title", "summary")
    @classmethod
    def reject_header_placeholders(cls, value: str) -> str:
        if PLACEHOLDER_PATTERN.search(value):
            raise ValueError(f"Unresolved placeholder detected in header value: {value!r}")
        return value


class RubricParameterScore(StrictModel):
    """Score for one rubric parameter computed deterministically from anchors."""

    parameter: str
    weight: float
    anchor_fraction: Literal[0.0, 0.5, 1.0]
    score: float
    rationale: str


class RubricScore(StrictModel):
    """Full 7-parameter 100-point rubric evaluation."""

    schema_completeness: RubricParameterScore
    legal_accuracy: RubricParameterScore
    clinical_safety: RubricParameterScore
    evidence_integrity: RubricParameterScore
    static_fidelity: RubricParameterScore
    cross_chapter_consistency: RubricParameterScore
    operational_clarity: RubricParameterScore
    total_score: float


class ChapterAuditReport(StrictModel):
    """Audit outcome for a single SOP chapter."""

    chapter_id: str
    status: ChapterStatus
    rubric: RubricScore | None = None
    hard_fail_gates: list[HardFailGate] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    findings: list[str] = Field(default_factory=list)
    scored: bool = True
    llm_anchors: dict[str, Any] | None = None


class AttemptRecord(StrictModel):
    """Preserved record of a single draft/repair/regeneration attempt."""

    attempt_number: int
    kind: Literal["initial", "targeted_repair", "full_regen"]
    raw_output: str
    errors: list[str] = Field(default_factory=list)
    repaired_fields: list[str] = Field(default_factory=list)


class ChapterCheckpoint(StrictModel):
    """Atomic per-chapter checkpoint persisted in run artifacts."""

    chapter_id: str
    input_fingerprint: str
    status: ChapterStatus
    draft: ChapterDraft | None = None
    audit: ChapterAuditReport | None = None
    evidence_ids: list[str] = Field(default_factory=list)
    attempts: list[AttemptRecord] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    provisional: bool = False


class RunManifest(StrictModel):
    """Top-level atomic run state and publication gate verdict."""

    run_id: str
    provider: str
    model: str
    prompt_version: str
    schema_version: str
    static_registry_hash: str
    corpus_manifest_hash: str
    college_docs_hashes: dict[str, str] = Field(default_factory=dict)
    overall_status: Literal["IN_PROGRESS", "PUBLISHABLE", "BLOCKED", "STATIC_ERROR"]
    effective_publishable_score: float = 0.0
    diagnostic_only_mean: float | None = None
    min_chapter_score: float | None = None
    active_hard_fail_gates: list[HardFailGate] = Field(default_factory=list)
    block_reasons: list[str] = Field(default_factory=list)
    chapters: dict[str, ChapterCheckpoint] = Field(default_factory=dict)
    consistency_conflicts: list[str] = Field(default_factory=list)
    human_approval_required: bool = True
    human_approved_by: str | None = None
    usage_summary: dict[str, Any] = Field(default_factory=dict)
