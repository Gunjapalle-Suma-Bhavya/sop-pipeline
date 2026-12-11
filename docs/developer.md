# Developer Manual

**Audience:** Engineers maintaining, extending, testing, and packaging the Mental Wellness Crisis Response SOP Pipeline.

---

## 1. Repository Architecture & Layout Reconciliation

Both source plans describe the same modular system with a starter layout (`sop/`) and a full packaged layout (`src/sop_pipeline/`). The target packaged layout is:

```text
sop-pipeline/
├── pyproject.toml                  # Package metadata & console entrypoint (`sop-pipeline`)
├── requirements.txt                # Strictly pinned dependencies (clean-env safe)
├── .env.example                    # Safe template (mock mode requires zero keys)
├── README.md                       # Quickstart, architecture summary, limitations
├── docs/
│   ├── design.md                   # Section 1 blueprint (1A–1H)
│   ├── ADR.md                      # Architecture Decision Records (Section 1H)
│   ├── failure_analysis.md         # Section 3 failure analysis (3A–3D) & 13-fault matrix
│   ├── operator.md                 # Operator manual
│   └── developer.md                # This developer manual
├── knowledge_base/                 # (Starter: corpus/) Four versioned corpora + manifest.json
│   ├── manifest.json               # Corpus versions, SHA-256 hashes, jurisdictions, status
│   ├── legal_regulatory/           # MHCA 2017, SC orders, UGC policy/guidelines, DPDP Act
│   ├── public_health/              # MoHFW NSPS 2022, Tele-MANAS, UMMEED, WHO LIVE LIFE
│   ├── institutional_ops/          # Synthetic college safety & hostel manual (zero PII)
│   └── approved_templates/         # Incident intake, call script, hospital transfer checklist
├── static_canonical/               # (Starter: static/) Immutable canonical JSON/YAML + checksums
│   ├── registry.json               # SemVer versions, effective dates, SHA-256 checksums
│   ├── ch02_legal_baseline.json    # Verbatim statutory rights & legal clauses
│   └── ch05_escalation_matrix.json # Verbatim synthetic 24x7 contacts & 112 / 14416
├── src/sop_pipeline/               # (Starter: sop/) Core Python package
│   ├── cli.py                      # Typer CLI (run, generate, audit, resume, repair) & exit codes
│   ├── config.py                   # Precedence: CLI > SOP_* env > YAML > defaults
│   ├── models/                     # Pydantic contracts (ChapterSpec, EvidenceChunk, ChapterDraft, Audit, Manifest)
│   ├── providers/                  # BaseLLMProvider, FaultInjectingMockProvider, Groq/Gemini/OpenAI
│   ├── rag/                        # Ingestion, ChromaDB+BM25 hybrid RRF retriever, sanitizer, evidence gate
│   ├── agents/                     # Generator, RepairAgent, Auditor, ConsistencyAuditor
│   ├── engine/                     # LangGraph orchestrator, token budgeter, atomic checkpoints, publish gate
│   └── utils/                      # SHA-256 hashing, JSONL event logger, citation verifier
├── tests/
│   ├── conftest.py                 # Synthetic fixtures & deterministic mock helpers
│   ├── test_rag_security.py        # Injection quarantine, jurisdiction/status pre-filter, abstention
│   ├── test_fault_injection.py     # All 13 mandatory fault-injection scenarios (Section 3.1)
│   └── test_cli_e2e.py             # Clean run, resume, and targeted repair E2E tests
└── ai_interaction_log/             # Disclosed AI transcripts (sanitized of keys/PII)
```

---

## 2. LangGraph State Machine

Every chapter (`CH-01`–`CH-08`) traverses the exact same production `StateGraph` in both mock and live modes:

```mermaid
flowchart LR
    START((START)) --> S1["check_static_integrity"]
    S1 -- "Hash/SemVer Error" --> EXIT4["Fail GATE_STATIC_INTEGRITY (exit 4)"]
    S1 -- "OK" --> S2["retrieve_evidence"]
    S2 -- "Fewer than 2 active chunks" --> ABSTAIN["INSUFFICIENT_EVIDENCE (call_count=0)"]
    S2 -- "Conflict" --> CONFLICT["SOURCE_CONFLICT"]
    S2 -- "OK" --> S3["generate_chapter"]
    S3 --> S4["validate_deterministic"]
    S4 -- "Errors & budget left (2 targeted + 1 regen)" --> S5["targeted_repair"]
    S5 --> S4
    S4 -- "Pass or Budget Exhausted" --> S6["audit_chapter"]
    S6 --> S7["cross_chapter_consistency"]
    S7 --> S8["publication_gate"]
    S8 --> END((END))
```

Atomic checkpoints (`write temp -> os.replace`) persist to `run_manifest.json` and per-chapter JSON files after every node.

---

## 3. Core Pydantic Data Contracts (`src/sop_pipeline/models/`)

All models inherit from `Strict(BaseModel)` with `model_config = ConfigDict(extra="forbid")` so unexpected LLM keys fail immediately:

- **`ChapterSpec`**: `id` (`CH-01`..`CH-08`), `title`, `type` (`static | dynamic | hybrid`), `dependencies: list[str]`, `required_fields`, `retrieval_queries`.
- **`EvidenceChunk`**: `chunk_id`, `doc_id`, `corpus`, `authority_tier`, `jurisdiction` (`IN | GLOBAL_WHO | US | ...`), `effective_date`, `status` (`active | superseded | ...`), `page_number`, `section_ref`, `source_url`, `sha256`, `text`.
- **`ChapterDraft`**: Strictly typed steps/fields with field-level validators rejecting unresolved placeholders via `re.compile(r"\b(TBD|TODO|XXX)\b|TBD_PHONE|\{\{.*?\}\}|\[INSERT.*?\]|\[.*?\]|<.*?>", re.I)`.
- **`RubricScore` & `ChapterAuditReport`**: 7 parameter scores (`Schema 15`, `Legal 25`, `Safety 20`, `Evidence 15`, `Static 10`, `Consistency 10`, `Clarity 5`), explicit rubric anchors, `hard_fail_gates: list[HardFailGate]`, and `status` (`ACCEPTED|PASS`, `ACCEPTED|FAIL`, `NOT_GENERATED`, `SKIPPED_UPSTREAM_FAILED`, `STATIC|FAIL`). Note: Python computes numeric totals from rubric anchors—never trust raw LLM arithmetic.
- **`RunManifest`**: Run ID, timestamps, per-chapter input fingerprints, attempt histories, and overall `PUBLISHABLE` / `BLOCKED` decision.

---

## 4. Common Extension Workflows

### A. Adding a New SOP Chapter to the DAG
1. Add a `ChapterSpec` entry defining `id`, `type`, `dependencies`, and `retrieval_queries`.
2. Verify the chapter DAG remains acyclic (topological sort check in the orchestrator).
3. If the chapter has immutable legal or contact invariants, create a versioned JSON file in `static_canonical/` and register its SHA-256 in `static_canonical/registry.json`.
4. Add targeted retrieval queries to the ~15-query RAG evaluation set (`recall@5`) and add corresponding E2E/fault tests.

### B. Ingesting New Authoritative Documents into ChromaDB + BM25
1. Place the source extract (e.g., via PyMuPDF page/section extraction) in the appropriate `knowledge_base/` subfolder (`legal_regulatory/`, `public_health/`, `institutional_ops/`, or `approved_templates/`).
2. Record `doc_id`, `authority_tier`, `jurisdiction` (`IN` or `GLOBAL_WHO`), `effective_date`, `status="active"`, `page_number`, `section_ref`, `source_url`, and `sha256` in `knowledge_base/manifest.json`.
3. Rebuild the local ChromaDB (`gemini-embedding-2` in live mode) and BM25 indexes. Remember: the embedding model name must be included in the index metadata and checkpoint fingerprint key.
4. Keep negative test fixtures (e.g., `jurisdiction="US"` FERPA, `status="superseded"` IPC 309, prompt-injection text) explicitly tagged so pre-filters and sanitizers remain verified.

### C. Updating Static Canonical Checksums
1. Edit `static_canonical/ch02_legal_baseline.json` or `ch05_escalation_matrix.json` and bump its SemVer (`version` and `effective_date`).
2. Recompute the exact SHA-256 digest and update `static_canonical/registry.json`.
3. Run `pytest tests/test_fault_injection.py` to confirm normal runs pass and deliberate tampering still triggers `STATIC_HASH_MISMATCH` / `GATE_STATIC_INTEGRITY` (exit `4`).

### D. Adding a New Rubric Gate or Deterministic Validator
1. Define the new enum value in `HardFailGate` (e.g., `GATE_NEW_RULE`).
2. Implement the deterministic check in the validator or cross-chapter consistency engine (never rely solely on prompt instructions).
3. Wire the gate into `publication_gate` so any trigger forces `status="BLOCKED"` (exit `3`) regardless of numeric mean.
4. Add a deterministic fault injection plan in `FaultInjectingMockProvider` and a corresponding regression test in `tests/test_fault_injection.py`.

---

## 5. Testing & Fault-Injection Harness

All 13 mandatory scenarios from [Failure Analysis](failure_analysis.md#reference-mandatory-13-scenario-fault-injection-matrix-section-31) must run offline via `FaultInjectingMockProvider` through the real production graph:

```bash
# Run full unit, RAG security, E2E, and 13 fault-injection tests with coverage
pytest -v --cov=sop_pipeline tests/
```

Required test invariants:
- `MockProvider` output is 100% deterministic across runs.
- Unrelated / weak queries return `INSUFFICIENT_EVIDENCE` with LLM drafter `call_count == 0`.
- Quarantined prompt-injection chunks are logged (`PROMPT_INJECTION_QUARANTINED`) and never reach the LLM prompt.
- `resume` asserts already-valid chapters are **not** regenerated (`call_count` unchanged).
- `BLOCKED` runs exit with code `3` (or `4` for static integrity) and write **no** `published_sop.json`.

---

## 6. Release & Clean-Checkout Verification Checklist

Execute these steps before tagging or submitting a release archive:

```bash
# 1. Verify clean working tree and zero leaked keys or PII
git status
# (Scan ai_interaction_log/ and codebase for API keys or real personal data)

# 2. Commit and capture exact 40-character SHA
git add .
git commit -m "Release v1.0: Mental Wellness Crisis Response SOP Pipeline"
git rev-parse HEAD

# 3. Build release ZIP directly from committed HEAD (excludes .git and ignored files)
git archive --format=zip --output=sop_crisis_pipeline_release.zip HEAD

# 4. Clean-environment unzip & verification
mkdir -p /tmp/clean_verify && unzip sop_crisis_pipeline_release.zip -d /tmp/clean_verify
cd /tmp/clean_verify
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt && pip install -e .
pytest -v
python -m sop_pipeline run --provider mock --run-id verify_full
python -m sop_pipeline generate --provider mock --run-id verify_gen
python -m sop_pipeline audit --run-id verify_gen
python -m sop_pipeline resume --run-id verify_full
python -m sop_pipeline repair --run-id verify_full --chapters CH-02
```

Also record the exact Python version used (e.g., `Python 3.11.x`) in `README.md` once the environment is verified, and ensure all demo artifacts (`pytest -v`, `PUBLISHED` mock run, `BLOCKED` exit code `3` fault run, and targeted `repair`) are reproducible from the extracted ZIP.
