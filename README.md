<<<<<<< HEAD
# Mental Wellness Crisis Response SOP Pipeline

An automated, safety-checked Standard Operating Procedure (SOP) drafting and auditing pipeline for Indian engineering college mental wellness crisis response. Rather than relying on an unconstrained chatbot, the system combines **verified static legal/emergency registries**, **local hybrid RAG** over authoritative Indian and WHO guidelines, **strict Pydantic contracts**, **automated rubric auditing**, **cross-chapter consistency checks**, and **hard-fail publication gates** before human counsellor sign-off.

> **Data Policy & Clinical Disclaimer:** All institutional examples, campus contacts, and student/hostel scenarios in this project are **100% synthetic (zero real PII)**. This pipeline does **not** diagnose, counsel, talk to students in distress, or replace emergency services (`112`) or trained professionals.

---

## Specification Reconciliation Note (PDF 1 & PDF 2)

This documentation set harmonizes both source project plans attached for this project:

| Aspect | PDF 1 (`sop-pipeline`) | PDF 2 (`sop-crisis-pipeline`) | Unified Standard Used in Docs |
| :--- | :--- | :--- | :--- |
| **Package / CLI** | `sop/` (`python -m sop.cli`) | `src/sop_pipeline/` (`sop-pipeline` / `python -m sop_pipeline`) | Standardized on `sop_pipeline` (`src/sop_pipeline/`, console script `sop-pipeline` or `python -m sop_pipeline`), noting the starter `sop/` layout in [Developer Manual](docs/developer.md). |
| **Live LLM Provider** | Groq (`openai/gpt-oss-120b`) / Gemini (`gemini-3.5-flash-lite`) | Groq / Gemini / OpenAI | Configured for **OpenAI API-compatible AI credits endpoints** (`--provider openai`, `OPENAI_API_KEY`, `OPENAI_BASE_URL`, `SOP_MODEL`), plus offline `FaultInjectingMockProvider` (`--provider mock`). |
| **Embeddings & RAG** | `gemini-embedding-2` + ChromaDB/BM25 | ChromaDB/HuggingFace + BM25 + TF-IDF/hash fallback | Current implementation runs **BM25 + deterministic hash-TF cosine + RRF (`k=60`)** offline; ChromaDB + live `/v1/embeddings` wiring remains optional/pending. |
| **Corpus & Static Paths** | `corpus/` & `static/` | `knowledge_base/` & `static_canonical/` | Standardized on `knowledge_base/` and `static_canonical/` with cross-references to starter `corpus/` and `static/`. |
| **Doc Filenames** | `docs/design.md`, `docs/operator.md`, `docs/developer.md` | `docs/ADR.md`, `docs/OPERATOR_MANUAL.md`, `docs/DEVELOPER_MANUAL.md` | Provided as `docs/design.md`, `docs/ADR.md`, `docs/failure_analysis.md`, `docs/operator.md`, and `docs/developer.md`. |

---

## Architecture at a Glance ("Smart Assembly Line")

1. **Locked Vault (`static_canonical/`)**: Statutory clauses (Mental Healthcare Act, 2017) and emergency numbers (`112`, Tele-MANAS `14416`, synthetic 24x7 campus contacts) are SemVer-versioned, SHA-256 sealed in `registry.json`, and injected verbatim—never paraphrased by an LLM.
2. **Verified Library (`knowledge_base/`)**: Hybrid search (BM25 + dense vector search fused with Reciprocal Rank Fusion, `k = 60`) filtered strictly to `status="active"` and `jurisdiction in ["IN", "GLOBAL_WHO"]`, guarded by a 3-layer prompt-injection sanitizer and an `INSUFFICIENT_EVIDENCE` abstention gate.
3. **Specialist Drafting & Validation**: A LangGraph `StateGraph` generates one chapter at a time (`CH-01` through `CH-08`) into strict Pydantic JSON schemas, verifies inline citations, and rejects placeholders (`TBD`, `TODO`, `{{...}}`, `[INSERT...]`).
4. **Targeted Repair & 100-Point Audit**: Failed fields undergo targeted repair (max 2 retries) before full regeneration (max 1 retry). An independent Auditor scores each chapter on a 7-parameter, 100-point rubric.
5. **Cross-Chapter Consistency & Publish Gate**: Compares emergency sequences, response SLAs, and contacts across chapters. Publication requires **100% required chapters accepted**, **zero hard-fail gates**, **every chapter score ≥ 80**, **aggregate mean ≥ 85**, and **human counsellor approval**.

---

## Quickstart (Offline Mock Mode)

Mock mode executes the full LangGraph orchestrator, RAG engine, validators, and checkpoint stack completely offline with zero API keys.

```bash
# 1. Create and activate a virtual environment
python -m venv .venv
source .venv/bin/activate        # On Windows PowerShell: .venv\Scripts\Activate.ps1

# 2. Install dependencies and package
pip install -r requirements.txt
pip install -e .

# 3. Copy environment template (mock mode requires no keys)
cp .env.example .env

# 4. Run the test suite (including all 13 fault-injection scenarios)
pytest -v

# 5. Run the full 8-chapter pipeline in mock mode
python -m sop_pipeline run --provider mock --run-id demo_ok
```

### Key CLI Commands

```bash
# Generate + Audit + Consistency + Gate (with optional BYOD college documents)
python -m sop_pipeline run --provider mock --run-id verify_full
python -m sop_pipeline run --provider mock --college-docs ./my_college_docs --run-id campus_01

# Generate drafts only, then audit separately
python -m sop_pipeline generate --provider mock --run-id verify_gen
python -m sop_pipeline audit --run-id verify_gen

# Resume an interrupted run (skips valid unchanged checkpoints)
python -m sop_pipeline resume --run-id verify_full

# Repair only specific failed chapters
python -m sop_pipeline repair --run-id verify_full --chapters CH-02

# Inject a deterministic fault to verify the publication gate blocks (exit code 3)
python -m sop_pipeline run --provider mock --fault-scenario ch03_contradiction --run-id demo_blocked

# Aggregate Section 3D multi-run defect metrics across outputs/
python -m sop_pipeline metrics --out outputs

# Launch PRD v2.0 4-Tab Streamlit Operator Control Panel (BYOD upload, scorecard, citations, sign-off)
streamlit run ui/app.py

# Launch optional read-only Streamlit scorecard viewer
streamlit run src/sop_pipeline/viewer.py
```

See [Operator Manual](docs/operator.md) for exit codes (`0, 2, 3, 4, 5`), scorecard interpretation, and `.env` setup for OpenAI-compatible AI credits runs.

---

## Documentation Index

- **[System Design Specification (Section 1: 1A–1H)](docs/design.md)** — Chapter DAG, static/dynamic split, component boundaries, RAG corpora & safety controls, 100-point rubric & gates, reliability/checkpointing, and CLI contract.
- **[Architecture Decision Records (ADRs)](docs/ADR.md)** — Six formal ADRs documenting tradeoffs and rationale.
- **[Failure Analysis & Review (Section 3: 3A–3D)](docs/failure_analysis.md)** — Run-state triage, root-cause investigation order, blocked scoring report, 100-run defect metrics framework, and the 13-scenario fault matrix.
- **[Operator Manual](docs/operator.md)** — Setup, mock vs. live execution, CLI reference, exit codes, and resume/repair workflows.
- **[Developer Manual](docs/developer.md)** — Repository structure, LangGraph diagram, schemas, adding chapters/sources/gates, fault-injection testing, and release packaging.

---

## Limitations & Pending Verifications

1. **Live Provider & Implementation Status**:
   - **Implemented & Verified:** Full offline pipeline (`--provider mock`), OpenAI-compatible live provider (`--provider openai` with `OPENAI_API_KEY` / `OPENAI_BASE_URL` / `SOP_MODEL`), static SHA-256 registry, 4 JSON corpora, ChromaDB + `/v1/embeddings` dense index with offline hash-TF fallback, PyMuPDF PDF ingestion (`ingest.py`), 15-query `recall@5` benchmark (`eval_rag.py`), prompt-injection sanitizer, LangGraph orchestrator, targeted repair, deterministic + LLM-blended rubric auditor, rule + LLM semantic cross-chapter consistency checker, Section 3D `metrics` aggregator, optional read-only Streamlit scorecard viewer (`viewer.py`), publication gate, CLI (`run`, `generate`, `audit`, `resume`, `repair`, `metrics`), and 31 automated tests.
   - **Pending User-Key Live Verification:** End-to-end live API smoke test against your real AI credits key/endpoint (`OPENAI_API_KEY` in `.env`) and recording the 2–3 minute demo walkthrough video.
2. **Statutory & Regulatory Currency Checks Required Before Live Release**:
   - **National Task Force Final Report**: Due 31 Oct 2026; verify whether the final published report is available and ingested into `knowledge_base/legal_regulatory/` before any live campus release.
   - **UGC Policy Staffing Ratio Ambiguity**: The UGC policy references both a counsellor requirement where 100+ students are enrolled and a 1:500 counsellor-to-student ratio; flag this ambiguity for institutional legal sign-off rather than letting an LLM resolve it.
   - **DPDP Act 2023 Commencement & Court Orders**: Confirm commencement status of relevant Digital Personal Data Protection Act, 2023 rules and retain exact citations to *Sukdeb Saha v. State of Andhra Pradesh*, 2025 INSC 893 (25 Jul 2025) and *Amit Kumar v. Union of India*, 2026 INSC 62 (15 Jan 2026).
3. **Local Index Scale & Injection Defense**: Local BM25 + dense RRF is intentionally scoped to curated institutional/statutory corpora (tens to thousands of chunks), not web-scale indexing. Regex/delimiter injection defense lowers—but cannot mathematically eliminate—prompt-injection risk, which is why deterministic schema/citation validators and human approval remain mandatory.
4. **Live Provider Dependency**: Live drafting/auditing relies on your OpenAI-compatible API endpoint (`OPENAI_API_KEY`, `OPENAI_BASE_URL`, `SOP_MODEL`) subject to network availability, credit balance, and rate limits.
5. **No Clinical Autonomy**: Outputs remain unapproved drafts until a qualified campus counsellor or designated officer signs off after the automated publish gate passes.
=======
# sop-pipeline
Mental Wellness Crisis Response SOP Pipeline
>>>>>>> cc53b4ff4f4ab3b90759ae465cb6976211d90278
