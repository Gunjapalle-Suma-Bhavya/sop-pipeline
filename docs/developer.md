# Developer Manual

**Audience:** Engineers maintaining, extending, testing, and packaging the **AegisCampus / Mental Wellness Crisis Response SOP Pipeline**.

---

## 1. Repository Architecture & Layout

```text
sop-pipeline/
├── pyproject.toml                  # Package metadata & console entrypoint (`sop-pipeline`)
├── requirements.txt                # Strictly pinned dependencies (clean-env safe)
├── .env.example                    # Safe template (mock mode requires zero keys)
├── README.md                       # Quickstart, architecture summary, limitations
├── docs/
│   ├── design.md                   # Section 1 blueprint (1A–1H)
│   ├── ADR.md                      # Architecture Decision Records
│   ├── failure_analysis.md         # Section 3 failure analysis & 13-fault matrix
│   ├── operator.md                 # Operator manual
│   └── developer.md                # This developer manual
├── knowledge_base/                 # Four versioned corpora + manifest.json
│   ├── manifest.json               # Corpus versions, SHA-256 hashes, jurisdictions, status, ingested_pdfs
│   ├── legal_regulatory/           # MHCA 2017, SC orders, UGC policy/guidelines, DPDP Act
│   ├── public_health/              # MoHFW NSPS 2022, Tele-MANAS, UMMEED, WHO LIVE LIFE
│   ├── institutional_ops/          # Default synthetic college safety & hostel manual (zero PII)
│   └── approved_templates/         # Incident intake, call script, hospital transfer checklist
├── static_canonical/               # Immutable canonical JSON payloads + checksums
│   ├── registry.json               # SemVer versions, effective dates, SHA-256 checksums
│   ├── ch01_core_sequence.json     # Canonical CH-01 emergency sequence invariants
│   ├── ch02_legal_baseline.json    # Verbatim statutory rights & legal clauses
│   └── ch05_escalation_matrix.json # Verbatim 24x7 contacts (112, 14416, +91-000-555-0100..0103)
├── src/sop_pipeline/               # Core Python package
│   ├── cli.py                      # Typer CLI (run, generate, audit, resume, repair, metrics, version)
│   ├── config.py                   # Precedence: CLI > SOP_* env > YAML > defaults (provider-isolated env)
│   ├── viewer.py                   # Split-pane inspection helpers & human sign-off (signoff.json)
│   ├── models/                     # Strict Pydantic contracts (ChapterSpec, EvidenceChunk, ChapterDraft, Audit, RunManifest)
│   ├── providers/                  # BaseLLMProvider, FaultInjectingMockProvider, OpenAICompatibleProvider (openai/groq/gemini)
│   ├── rag/                        # byod.py (BYOD + PII gate), dense_index.py (ChromaDB), retriever.py (BM25+RRF), ingest.py, eval_rag.py, sanitizer.py
│   ├── agents/                     # auditor.py (100-pt rubric, negation-aware safety check), consistency.py
│   ├── engine/                     # orchestrator.py (LangGraph StateGraph), static_integrity.py, token_budgeter.py, telemetry.py
│   └── utils/                      # citations.py (dotted Pydantic path extraction), hashing.py, logger.py, latex_pdf.py
├── ui/
│   └── app.py                      # Streamlit Operator Control Panel (AegisCampus, BYOD upload, LaTeX/PDF download, spend bar)
└── tests/                          # 63 offline unit, RAG, fault-injection, UI, and architecture tests
```

---

## 2. LangGraph State Machine & Execution Modes

Every chapter (`CH-01`–`CH-08`) executes through the shared `build_chapter_graph` `StateGraph` (`src/sop_pipeline/engine/orchestrator.py`):

```mermaid
flowchart LR
    START((START)) --> S0["verify_static_registry"]
    S0 -- "Hash/SemVer Error" --> EXIT4["Fail GATE_STATIC_INTEGRITY (exit 4)"]
    S0 -- "OK" --> S1["retrieve_node (BM25 + Dense RRF + Quarantine + Min Relevance)"]
    S1 -- "INSUFFICIENT_EVIDENCE / SOURCE_CONFLICT" --> ENDNODE["finish_node (NOT_GENERATED)"]
    S1 -- "repair_existing=True & parseable" --> S4["repair_node"]
    S1 -- "OK" --> S2["generate_node (deterministic static for CH-02/CH-05 in live mode; else provider.complete)"]
    S2 --> S3["validate_node (JSON + placeholders + dotted Pydantic schema paths + citations)"]
    S3 -- "Errors & repair budget left" --> S4
    S4 --> S3
    S3 -- "Errors & regen budget left" --> S2
    S3 -- "Pass or Budget Exhausted" --> S5["audit_node (code rules + mandatory live AI anchors)"]
    S5 -- "ACCEPTED|FAIL & budget left" --> S4
    S5 --> ENDNODE
```

### Key Runtime Guarantees
- **Deterministic Static Assembly (`CH-02`, `CH-05`):** Non-faulted/live runs assemble `CH-02` and `CH-05` directly from `static_canonical/*.json` via `_build_static_chapter_draft_json` without calling `provider.complete()`, preventing paraphrasing drift and eliminating wasted completion tokens. `audit_chapter_draft` also checks verbatim statutory section numbers (`115`, `23`, `94`, `97`) and canonical helpline strings (`112`, `14416`, `+91-000-555-0100..0103`).
- **Exact Schema Field-Path Extraction & Targeted Repair (`citations.py`, `orchestrator.py`):**
  - `validate_draft_deterministic` formats Pydantic `ValidationError` locations into dotted paths (e.g., `steps[2].evidence_ids`) via `_format_pydantic_loc` instead of collapsing errors to `["$"]`.
  - `repair_node` hashes passing steps (`passing_hashes`) so targeted repairs cannot silently mutate passing steps, while skipping step-locking when `failing_fields` is empty or root-level (`"$"`, `"steps"`).
  - `mode == "repair"` routes through `build_chapter_graph` (`repair_existing=True`) with seeded `failing_fields`, `errors`, timeout retries, and post-repair audit.
- **Negation-Aware Clinical Safety (`auditor.py`):** `has_unsafe_coercive_instruction` evaluates clause boundaries so prohibition statements (*"avoid ... physical restraint"*, *"seclusion ... strictly prohibited"*) pass while affirmative coercive/seclusion directives still fail `GATE_SAFETY_VIOLATION`.
- **Fail-Closed `UNAUDITED` Status & Rule Priority (`auditor.py`):** In live mode (`require_llm_audit=True`), missing/invalid/timed-out AI auditor or consistency responses mark the affected chapter `UNAUDITED` (`scored=False`) and force `BLOCKED` (exit `3`). Code hard-fail gates always override AI rubric scores (`min(code_fraction, ai_fraction)`).
- **BYOD Persistence & Audit Continuity (`byod.py`, `orchestrator.py`, `cli.py`):** Uploading college docs persists ingested `EvidenceChunk`s to `outputs/<run-id>/byod_chunks.json`. Subsequent `audit` / `repair` commands accept `--college-docs`, inherit `provider`/`model` from `run_manifest.json` when omitted, and restore `byod_chunks.json` if `--college-docs` is not re-supplied.
- **LaTeX & PyMuPDF Publication (`latex_pdf.py`):** On `PUBLISHABLE`, `generate_playbook_latex_and_pdf` writes `published_sop.tex` and compiles `published_sop.pdf` (`pdflatex`/`tectonic` with `MIKTEX_ENABLE_INSTALLER=f`, `15s` timeout, UTF-8 safe decode, and automatic fallback to PyMuPDF rendering).

---

## 3. Dense Index & Hybrid RAG (`src/sop_pipeline/rag/`)

- **`ChromaDenseIndex` (`dense_index.py`):** Persists collections keyed by normalized `embedding_model` and checks `(corpus_sig, collection.count(), embedding_dim)` before reuse. Any mismatch in chunk hashes, model, or embedding dimension (`InvalidDimensionException` or stored `embedding_dim != len(q_vec)`) automatically deletes and rebuilds the collection cleanly.
- **`HybridRetriever` (`retriever.py`):** Executes metadata pre-filtering (`status="active"`, `jurisdiction in {"IN", "GLOBAL_WHO"}`), injection quarantine (`sanitizer.py`), BM25 + dense RRF (`k=60`), token-overlap + `min_relevance_score` gating (wired from `SOPConfig`), evidence abstention (`INSUFFICIENT_EVIDENCE`), and same-tier contradiction detection (`SOURCE_CONFLICT`).
- **RAG Evaluation (`eval_rag.py`):** Evaluates 15 queries for `recall@5 >= 0.85` and `abstention_accuracy == 1.0`.

---

## 4. Testing & Verification

Run the full offline suite (`tests/conftest.py` isolates temp workspace copies ignoring `.chroma` caches):

```bash
.\.venv\Scripts\pytest.exe -v
```

Test coverage (`63` tests across 11 files):
- `tests/test_fault_injection.py`: 13 mandatory fault-injection matrix tests.
- `tests/test_audit_repair_and_live_gates.py`: Audit-to-repair recovery, live `UNAUDITED` fail-closed tests, consistency failure blocking, and rule priority.
- `tests/test_root_cause_repairs.py`: Dotted Pydantic path extraction, clause-level safety negation vs. directives, and empty `evidence_ids` / root schema recovery.
- `tests/test_phase2_architecture.py`: Deterministic live assembly of `CH-02`/`CH-05`, canonical helpline audit checks, graph-based `repair` mode, `audit` provider/BYOD cache continuity, and YAML config/`min_relevance_score` wiring.
- `tests/test_byod_ingestion.py`, `tests/test_rag_security.py`, `tests/test_rag_dense_ingest_eval.py`: BYOD parsing, PII blocking, injection quarantine, Chroma dimension rebuilds, and RRF evaluation.
- `tests/test_openai_provider.py`, `tests/test_consistency_and_telemetry.py`, `tests/test_latex_pdf.py`, `tests/test_ui_app.py`, `tests/test_cli_e2e.py`, `tests/test_viewer_and_release.py`: Provider transports, telemetry metrics, LaTeX/PDF fallback, Streamlit `AppTest` smoke, CLI E2E, and secret-leak guardrails.

---

## 5. Release & Clean-Checkout Verification

```bash
git status -s
git add -A
git commit -m "Release v1.0: Mental Wellness Crisis Response SOP Pipeline"
git archive --format=zip --output=sop_crisis_pipeline_release.zip HEAD
```

Extract `sop_crisis_pipeline_release.zip` into a clean directory, install `requirements.txt` + `-e .`, and run `pytest -v` plus `python -m sop_pipeline run --provider mock --run-id verify_full`.
