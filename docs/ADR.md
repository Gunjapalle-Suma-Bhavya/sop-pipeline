# Architecture Decision Records (ADRs)

This document records the core architectural decisions for **AegisCampus / Mental Wellness Crisis Response SOP Pipeline**.

---

## ADR-001: LangGraph `StateGraph` with Deterministic Python Rules vs. Autonomous Agent Loops

- **Status:** Accepted
- **Context:** The pipeline must orchestrate retrieval, drafting, deterministic validation, targeted repair, independent auditing, cross-chapter consistency checks, and atomic checkpointing across an 8-chapter DAG (`CH-01`..`CH-08`) while isolating failures so independent chapters continue.
- **Decision:** Use **LangGraph (`StateGraph`)** for explicit node/edge state transitions while keeping all pass/fail logic, retry budgets, SHA-256 verification, safety gates, numeric scoring, and publication gating in **pure deterministic Python**.
- **Consequences:**
  - (+) Explicit, inspectable DAG transitions (`retrieve -> generate -> validate <-> repair -> audit -> consistency -> publication_gate`) shared cleanly by both `run`/`resume` and `repair` modes.
  - (+) Zero LLM autonomy over gate decisions or rubric arithmetic.
  - (–) Adds a pinned framework dependency (`langgraph==1.3.1`).

---

## ADR-002: OpenAI-Compatible HTTP Client + Provider Presets (`openai`, `groq`, `gemini`, `mock`) vs. Local Weights

- **Status:** Accepted (Updated)
- **Context:** Campus teams and reviewers run on standard laptops without GPUs, using either OpenAI-compatible AI credits gateways (`OPENAI_API_KEY` / `OPENAI_BASE_URL`), Groq (`GROQ_API_KEY`), Gemini OpenAI-compatible endpoints (`GEMINI_API_KEY`), or offline mock execution.
- **Decision:** Use a unified **`OpenAICompatibleProvider`** built on `httpx` with isolated per-provider env resolution (preventing `OPENAI_MODEL` / `OPENAI_BASE_URL` leakage into `groq`/`gemini` runs), paired with offline **`FaultInjectingMockProvider`**.
- **Consequences:**
  - (+) Zero GPU or local model weight downloads; identical orchestration across mock and live providers.
  - (+) Built-in `usage_summary` token/call telemetry surfaced directly in CLI manifests and the UI top bar.

---

## ADR-003: Local Hybrid RAG (BM25 + Dimension-Safe ChromaDB + RRF) with BYOD & PII Gate

- **Status:** Accepted (Updated)
- **Context:** SOP chapters combine national statutory/public-health sources with institution-specific hostel/clinic rules (BYOD uploads), while strictly blocking foreign (`US`) or `superseded` chunks, prompt injections, and personal identifiers (PII).
- **Decision:**
  1. Combine `rank-bm25` lexical ranking with local persistent `ChromaDenseIndex` (or offline hash-TF dense vectors in mock mode), fused via Reciprocal Rank Fusion (`k = 60`), token overlap, and configurable `min_relevance_score`.
  2. Store `embedding_dim` alongside `embedding_model` and `corpus_sig` in Chroma collection metadata and rebuild automatically on dimension mismatches.
  3. Validate uploaded BYOD docs (`.pdf`, `.md`, `.txt`, `.yaml`, `.yml`, `.json`) through `scan_text_for_pii` before replacing `institutional_ops` chunks, persisting a run-local `byod_chunks.json` snapshot for subsequent `audit`/`repair` runs.
- **Consequences:**
  - (+) Zero `.chroma` dimension crashes when switching embeddings or running clean isolated tests.
  - (+) Reproducible citation resolution across `generate -> audit` and `run -> repair` even without re-passing `--college-docs`.

---

## ADR-004: Deterministic Static Assembly & SHA-256 Integrity Verification (`CH-02`, `CH-05`)

- **Status:** Accepted (Updated)
- **Context:** Minor LLM paraphrasing of `MHCA 2017` statutory provisions (`CH-02`) or a single altered digit in emergency numbers (`112`, Tele-MANAS `14416`, synthetic campus helplines `+91-000-555-0100..0103` in `CH-05`) creates safety and legal hazards.
- **Decision:**
  1. Store immutable legal clauses and escalation rosters under `static_canonical/` with SemVer metadata and SHA-256 digests in `registry.json` (verified up front; exit `4` on mismatch).
  2. In non-faulted/live runs, assemble `CH-02` and `CH-05` deterministically from `static_canonical/*.json` via `_build_static_chapter_draft_json` without calling `provider.complete()`.
  3. Deterministically verify required statutory section numbers (`115`, `23`, `94`, `97`) and canonical `CH-05` phone digits in `audit_chapter_draft`, triggering `GATE_STATIC_INTEGRITY` on any omission.
- **Consequences:**
  - (+) Eliminates paraphrasing drift and saves completion tokens on static canonical chapters while still running full live auditing and consistency checks.

---

## ADR-005: Dotted-Path Targeted Repair + Clause-Level Safety & Fail-Closed `UNAUDITED` Gates

- **Status:** Accepted (Updated)
- **Context:** Coarse error reporting (`["$"]`) previously locked broken steps in `passing_hashes` during repair, while 1-word lookbehinds in safety regexes falsely flagged prohibition statements (*"avoid ... using physical restraint"*). Meanwhile, silent fallback to code-only scores when a live AI auditor timed out created a false-pass risk.
- **Decision:**
  1. Extract exact Pydantic error locations (`steps[i].field`) in `validate_draft_deterministic` and skip `passing_hashes` locking when whole-document/steps schema errors (`"$"`, `"steps"`) occur.
  2. Evaluate coercive/seclusion wording per clause (`has_unsafe_coercive_instruction`) so clear prohibitions pass while affirmative coercive instructions remain blocked.
  3. Mark chapters `UNAUDITED` (`scored=False`) and force `BLOCKED` whenever live AI auditing or cross-chapter AI consistency fails, times out, or returns malformed JSON, enforcing `min(code_fraction, ai_fraction)` and hard-fail gate precedence.
- **Consequences:**
  - (+) Localized repairs converge reliably on schema/citation errors and safety-wording issues without weakening hard-fail boundaries.

---

## ADR-006: LaTeX Publication Pipeline with Non-Interactive PyMuPDF Fallback (`latex_pdf.py` + `ui/app.py`)

- **Status:** Accepted (New)
- **Context:** Operators need readable, publication-grade printable PDFs and `.tex` sources directly from `PUBLISHABLE` runs and the Streamlit UI without MiKTeX auto-installer prompts stalling headless runs or tests.
- **Decision:** Generate structured `published_sop.tex` and compile via native `pdflatex`/`tectonic` with `MIKTEX_ENABLE_INSTALLER=f`, a `15s` timeout per pass, UTF-8 replacement decoding, and automatic fallback to PyMuPDF (`pymupdf-latex-fallback`). Gate formal human counsellor sign-off through `signoff.json` in `ui/app.py`.
- **Consequences:**
  - (+) Fast, bounded PDF generation across machines with or without a full TeX distribution installed.
