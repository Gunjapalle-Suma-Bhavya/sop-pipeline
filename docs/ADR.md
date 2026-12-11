# Architecture Decision Records (Section 1H)

This document records the six core architectural decisions for the **Mental Wellness Crisis Response SOP Pipeline**, reconciling both source specifications (PDF 1 Section 2.8 and PDF 2 Section 4.6 / 1H).

---

## ADR-001: LangGraph `StateGraph` with Deterministic Python Rules vs. Custom State Machine or Autonomous Agent Framework

- **Status:** Accepted
- **Context:** The pipeline must orchestrate retrieval, drafting, deterministic validation, targeted repair, independent auditing, cross-chapter consistency checks, and atomic checkpointing across an 8-chapter DAG while isolating failures so unrelated chapters continue.
- **Decision:** Use **LangGraph (`StateGraph`)** for explicit node/edge state transitions while keeping all pass/fail logic, retry budgets, SHA-256 verification, and publication gating in **pure deterministic Python**.
- **Alternatives Considered:**
  - *Custom ad-hoc state machine:* Fewer dependencies, but requires reimplementing graph routing, typed state merges, and conditional loops manually.
  - *Autonomous tool-calling agent frameworks:* Too non-deterministic; giving the drafter autonomous tool loops risks prompt-injection execution and unpredictable control flow.
- **Consequences:**
  - (+) Explicit, inspectable DAG transitions (`retrieve -> draft -> validate -> repair -> audit -> consistency -> gate`) and clean separation between probabilistic LLM nodes and deterministic Python guards.
  - (+) Optional LangSmith tracing (`LANGCHAIN_TRACING_V2=true`) integrates cleanly in live mode while staying off in mock mode.
  - (–) Adds a pinned framework dependency (`langgraph==1.3.1`).

---

## ADR-002: Hosted OpenAI API-Compatible Model Endpoint (`OPENAI_API_KEY` / `OPENAI_BASE_URL`) vs. Local Language Models

- **Status:** Accepted (Updated for OpenAI-Compatible AI Credits Endpoint)
- **Context:** Reviewers and campus teams must run the pipeline on standard laptops without GPU hardware or multi-gigabyte model downloads. In addition, the project uses an OpenAI API-compatible AI credits key (`OPENAI_API_KEY`, optional `OPENAI_BASE_URL`) instead of separate Groq/Gemini keys.
- **Decision:** Use a single **OpenAI Chat Completions API-compatible provider** (`OpenAICompatibleProvider` via `httpx`) defaulting to `gpt-4o-mini` (configurable via `SOP_MODEL` / `OPENAI_MODEL` and `OPENAI_BASE_URL`), while keeping **`FaultInjectingMockProvider`** offline by default and using **no local LLM**.
- **Alternatives Considered:**
  - *Local open-weight models (Ollama / vLLM):* Avoids API keys, but breaks clean-checkout portability on CPU-only laptops and slows CI verification.
  - *Separate Groq/Gemini SDKs:* Replaced by a single OpenAI-compatible HTTP client matching the user's AI credits key and supporting any compatible gateway.
- **Consequences:**
  - (+) Zero GPU or local weight downloads; works with OpenAI and any OpenAI-compatible AI credits proxy (`OPENAI_BASE_URL`).
  - (–) Live runs require `OPENAI_API_KEY`, network access, rate-limit backoff, and explicit provider timeout handling (tested via Fault #8).

---

## ADR-003: Local Hybrid RAG (BM25 + ChromaDB + RRF) vs. Hosted Vector Database

- **Status:** Accepted
- **Context:** The SOP draws from four curated, versioned local corpora (`legal_regulatory`, `public_health`, `institutional_ops`, `approved_templates`) and must run completely offline in mock mode with deterministic provenance (`chunk_id`, `status`, `jurisdiction`, `page_number`, `sha256`).
- **Decision:** Use **local persistent ChromaDB** (with `gemini-embedding-2` in live mode, or offline TF-IDF/hash embeddings in mock mode) combined with **`rank-bm25`** lexical search, fused via **Reciprocal Rank Fusion (`k = 60`, top-8 narrowed to top-5)** and strict metadata pre-filtering (`status="active"`, `jurisdiction in ["IN", "GLOBAL_WHO"]`).
- **Alternatives Considered:**
  - *Hosted vector database (Pinecone, Qdrant Cloud, Weaviate Cloud):* Adds network dependency, credentials, and external state that break zero-key clean-checkout verification.
  - *Pure dense search or pure BM25:* Dense search alone can miss exact statutory section numbers (e.g., `MHCA Sec. 115` or `14416`), while BM25 alone misses semantic phrasing.
- **Consequences:**
  - (+) 100% reproducible, local, and offline-capable in mock mode; preserves exact chunk hashes and metadata filters.
  - (–) Limited to curated institutional/statutory corpus scale (hundreds to low thousands of chunks), which fits this domain.

---

## ADR-004: Verbatim SHA-256 Static Injection vs. LLM-Generated Statutory & Contact Text

- **Status:** Accepted
- **Context:** Even minor LLM paraphrasing of Indian statutory rights (`MHCA 2017` ss. 4, 23, 94, 97, 115) or a single altered digit in emergency numbers (`112`, Tele-MANAS `14416`, synthetic 24x7 campus helpline) can cause severe operational or legal harm.
- **Decision:** Store immutable legal clauses (`CH-02`), escalation directories (`CH-05`), and core emergency sequence invariants (`CH-01`) as SemVer-versioned JSON/YAML files under `static_canonical/` with SHA-256 checksums in `registry.json`. Inject them **verbatim** via deterministic template slots and verify hashes pre-generation and post-assembly.
- **Alternatives Considered:**
  - *Prompt-injected legal/contact drafting by the LLM:* Risk of subtle wording drift, omitted statutory caveats, or hallucinated phone extensions.
- **Consequences:**
  - (+) Zero wording drift on critical clauses and numbers; tampering or staleness immediately triggers `GATE_STATIC_INTEGRITY` (exit code `4`).
  - (–) Requires manual upkeep and re-versioning of `static_canonical/` files and `registry.json` hashes when laws or synthetic rosters change. (Hashes detect modifications, not initial human authoring errors.)

---

## ADR-005: Targeted Field-Level Repair + Atomic Checkpointing vs. Full Chapter Regeneration

- **Status:** Accepted
- **Context:** When a chapter fails a single field check (e.g., a placeholder in one step or an unsupported citation ID), regenerating the entire chapter wastes tokens, risks breaking previously valid fields, and increases latency. Interrupted runs also must not discard already-validated chapters.
- **Decision:**
  1. Perform up to **2 targeted field-level repairs**—sending only failing field paths, violation diagnostics, and targeted evidence while hashing passing fields to verify they are untouched—before falling back to **1 full chapter regeneration**.
  2. Write `run_manifest.json` and chapter artifacts **atomically** (`temp file -> os.replace`) with full input fingerprints (`SHA-256(prompt_version + schema_version + model_settings + static_registry_hash + corpus_hash + upstream_hashes)`).
- **Alternatives Considered:**
  - *Full chapter regeneration on every validation error:* Simpler code, but non-local mutations frequently introduce new defects into previously valid sections.
- **Consequences:**
  - (+) Preserves passing fields, converges faster on localized defects, enables idempotent `resume` and targeted `repair`, and preserves all attempt diffs for root-cause auditing.
  - (–) More validation and field-merging logic to maintain and unit test.

---

## ADR-006: Independent Hard-Fail Gates & Shared-Path Fault-Injecting `MockProvider` vs. Average-Only Scoring & Separate Demo Script

- **Status:** Accepted
- **Context:** In safety-critical emergency SOPs, a high aggregate average (e.g., 91/100 across 7 chapters) can mask a missing chapter, a `TBD` phone number, or a fatal timing contradiction (e.g., waiting 24 hours before calling `112`). Furthermore, demo-only scripts create false confidence when they bypass the production orchestrator.
- **Decision:**
  1. Enforce **six independent hard-fail gates** (`GATE_SCHEMA_OR_PLACEHOLDER`, `GATE_UNSUPPORTED_CLAIM`, `GATE_STATIC_INTEGRITY`, `GATE_CROSS_CHAPTER_CONTRADICTION`, `GATE_INCOMPLETE_COVERAGE`, `GATE_SAFETY_VIOLATION`) alongside numeric thresholds (every chapter $\ge 80$, aggregate mean $\ge 85$, 100% coverage, human sign-off).
  2. Route `FaultInjectingMockProvider` through the **exact same LangGraph pipeline, RAG engine, validators, and checkpoint stack** as live providers.
- **Alternatives Considered:**
  - *Average-score-only release gate:* Dangerously hides single-chapter safety failures behind high scores on other chapters.
  - *Separate offline demo script:* Leaves the real orchestration, retry, and checkpoint paths untested offline.
- **Consequences:**
  - (+) Guarantees that every test in the 13-scenario fault matrix proves real production behavior; ensures zero unsafe SOPs are released.
  - (–) Fewer automatic passes (stricter release bar) and requires maintaining deterministic fault fixtures alongside code changes.
