# Operator Manual

**Audience:** Campus safety coordinators, engineering operators, and qualified counsellors reviewing SOP runs.  
**Data Policy:** All institutional rosters, campus contacts, and student examples in this pipeline are **synthetic** (zero real PII). The system generates draft SOPs only and **never** diagnoses, counsels, or replaces emergency services (`112`) or Tele-MANAS (`14416`).

---

## 1. Clean-Environment Setup

Run all commands from the repository root (`sop-pipeline/`):

```bash
# Create and activate a Python 3.11+ virtual environment
python -m venv .venv
source .venv/bin/activate        # Windows PowerShell: .venv\Scripts\Activate.ps1

# Install pinned dependencies and editable package
pip install -r requirements.txt
pip install -e .

# Create local .env from template (mock mode needs no keys)
cp .env.example .env
```

---

## 2. Mock vs. Live Configuration (`.env` and Precedence)

Configuration settings resolve in strict precedence order:
1. **CLI flags** (e.g., `--provider openai`, `--model gpt-4o-mini`, `--run-id run_01`)
2. **`SOP_*` / `OPENAI_*` environment variables** (e.g., `SOP_PROVIDER`, `SOP_MODEL`, `OPENAI_API_KEY`, `OPENAI_BASE_URL`)
3. **YAML config file** (if provided)
4. **Built-in defaults** (`provider=mock`)

### Mock Mode (Offline, Default)
Requires **zero API keys** and **zero network access**, executing the full LangGraph orchestrator, BM25/offline retrieval, deterministic validators, and checkpointing:
```env
SOP_PROVIDER=mock
LANGCHAIN_TRACING_V2=false
```

### Live Mode (OpenAI-Compatible AI Credits Key)
Never commit `.env` or API keys to Git. Configure your OpenAI-compatible API key, optional custom base URL (`OPENAI_BASE_URL` for your AI credits gateway), and model name (`SOP_MODEL`):
```env
SOP_PROVIDER=openai
OPENAI_API_KEY=<your-openai-compatible-key>
OPENAI_BASE_URL=https://api.openai.com/v1
SOP_MODEL=gpt-4o-mini
OPENAI_EMBEDDING_MODEL=text-embedding-3-small

# Optional tracing (off by default)
LANGCHAIN_TRACING_V2=false
```

---

## 3. CLI Command Reference

Invoke via `python -m sop_pipeline <command>` (or `sop-pipeline <command>` when installed; starter skeleton uses `python -m sop.cli`).

| Command | Purpose | Example |
| :--- | :--- | :--- |
| **`run`** | Full end-to-end pipeline: static integrity check, retrieval, drafting, deterministic validation, targeted repair, rubric audit, consistency check, and publication gate. | `python -m sop_pipeline run --provider mock --run-id verify_full` |
| **`generate`** | Runs static integrity, retrieval, drafting, deterministic validation, and targeted repair without running the final rubric audit / gate. | `python -m sop_pipeline generate --provider mock --run-id verify_gen` |
| **`audit`** | Runs the 100-point rubric Auditor, cross-chapter consistency check, and publication gate over existing generated drafts. | `python -m sop_pipeline audit --run-id verify_gen` |
| **`resume`** | Loads `run_manifest.json` and skips chapters whose input fingerprint matches unchanged valid checkpoints; retries failed/missing chapters (`CH-04+`). | `python -m sop_pipeline resume --run-id verify_full` |
| **`repair`** | Targets only specified failed chapter(s) (e.g., `CH-02`), applies field-level repair, and re-runs cross-chapter consistency and the publication gate. | `python -m sop_pipeline repair --run-id verify_full --chapters CH-02` |
| **`version`** | Prints CLI version (`0.1` / `1.0`). | `python -m sop_pipeline version` |

### Fault-Injection Testing Flag (Mock Provider)
To verify safety gates in mock mode, pass `--fault-scenario`:
```bash
python -m sop_pipeline run --provider mock --fault-scenario ch03_contradiction --run-id demo_blocked
```

---

## 4. Exit Code Table

| Exit Code | Meaning | Operator Action |
| :---: | :--- | :--- |
| **`0`** | **`PUBLISHABLE` / Success** — All 8 chapters `ACCEPTED + PASS`, zero hard-fail gates, each chapter $\ge 80$, aggregate mean $\ge 85$. | Proceed to **Human Counsellor Sign-Off** (Section 6). |
| **`2`** | **CLI Usage or Configuration Error** — Invalid flag, unknown provider, or malformed YAML/env config. | Fix command arguments or `.env` configuration. |
| **`3`** | **`BLOCKED` by Gate** — One or more hard-fail gates triggered, a chapter scored `< 80`, or a chapter was `NOT_GENERATED` / `SKIPPED_UPSTREAM_FAILED`. | Inspect the diagnostic scorecard; run `resume` or `repair` as needed. |
| **`4`** | **Static Integrity Error** — `STATIC_HASH_MISMATCH` or `STALE_STATIC_SOURCE` in `static_canonical/registry.json`. | Do **not** patch via LLM; verify `static_canonical/` files and re-run checksum registration. |
| **`5`** | **Unhandled Runtime Crash** — Unexpected OS, I/O, or uncaught exception. | Inspect stderr and `run_events.jsonl`; fix environment issue and `resume`. |

---

## 5. Reading Statuses & Scorecards

### Chapter Statuses
- `ACCEPTED | PASS` (or `VALIDATED`): Passed deterministic validation and rubric audit ($\ge 80$, zero hard fails).
- `ACCEPTED | FAIL`: Drafted, but failed a deterministic or audit gate (e.g., `GATE_SCHEMA_OR_PLACEHOLDER`). Eligible for `repair`.
- `NOT_GENERATED`: Provider timed out or failed across retry budget (e.g., `CH-04` timeout). Retryable via `resume`.
- `SKIPPED_UPSTREAM_FAILED`: Automatically paused because a required upstream chapter has no draft (e.g., `CH-06..CH-08` skipped when `CH-04` is `NOT_GENERATED`).
- `STATIC | FAIL`: Canonical static file missing evidence, stale SemVer, or hash mismatch. Fix at source in `static_canonical/`.
- `NOT_SCORED` (`NULL`): Chapter was never generated or skipped. **Never** treated as `0` and never silently omitted from scorecards.

### Interpreting `PUBLISHED` vs. `BLOCKED`
- A **`BLOCKED`** banner always lists every active hard-fail gate first (`GATE_SCHEMA_OR_PLACEHOLDER`, `GATE_UNSUPPORTED_CLAIM`, `GATE_STATIC_INTEGRITY`, `GATE_CROSS_CHAPTER_CONTRADICTION`, `GATE_INCOMPLETE_COVERAGE`, `GATE_SAFETY_VIOLATION`).
- Look at **minimum chapter score** and **coverage** before looking at any mean. If `effective_publishable_score = 0 (BLOCKED)`, a high `diagnostic_only_mean` does **not** permit release.

---

## 6. Human Approval & Pre-Release Verification

Even when the CLI exits with `0` (`PUBLISHABLE`), the SOP is **never auto-approved**. Before releasing to hostel wardens, faculty, or campus security:
1. **Counsellor / Officer Sign-Off:** A qualified campus counsellor or designated officer must review the generated chapters, verify synthetic placeholders were replaced only via approved static campus rosters, and sign off.
2. **Regulatory Currency Check:**
   - Confirm whether the **National Task Force final report** (due 31 Oct 2026) has been published and ingested.
   - Confirm institutional legal decision on the **UGC staffing ratio ambiguity** (100+ enrolled students requirement vs. `1:500` ratio).
   - Confirm current **DPDP Act, 2023** commencement status.

---

## 7. Troubleshooting Guide

| Symptom | Likely Cause | Resolution |
| :--- | :--- | :--- |
| `401` / `Missing OPENAI_API_KEY` or `404 model_not_found` | Invalid key, wrong `OPENAI_BASE_URL`, or unsupported model on your credits endpoint | Set `OPENAI_API_KEY`, `OPENAI_BASE_URL`, and `--model` / `SOP_MODEL` to an active model on your endpoint. |
| `ModuleNotFoundError: sop` / `sop_pipeline` | Command not run from repo root or editable package not installed | Run `pip install -e .` and execute `python -m sop_pipeline ...` from repo root. |
| Every chapter returns `NO_EVIDENCE` / `INSUFFICIENT_EVIDENCE` | Corpus chunks missing `status="active"` or `jurisdiction="IN"` / `"GLOBAL_WHO"` | Inspect `knowledge_base/manifest.json` metadata and verify calibrated relevance threshold. |
| Old results keep getting reused | Input fingerprint matched previous checkpoint in the same `--run-id` folder | Use a new `--run-id` / `--out` folder, or verify prompt/schema/corpus hashes changed in checkpoint key. |
| `SCHEMA` error on every live LLM call | Model returned prose around JSON or violated `extra="forbid"` | Inspect saved raw reply in run artifacts; tighten system prompt / `response_json_schema`. |
| `resume` regenerates already-passed chapters | Upstream hash, `prompt_version`, `model_settings`, or `static_canonical` hash changed | Check `run_manifest.json` input fingerprints to identify which input mutated. |
| `repair` cannot fix `CH-02` or `CH-05` | Missing institutional datum in RAG corpus or broken static canonical file | Add verified fact to `knowledge_base/` or fix `static_canonical/` and update `registry.json` hashes; never let LLM invent contacts. |
