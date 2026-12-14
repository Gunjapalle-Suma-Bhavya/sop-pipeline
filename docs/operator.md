# Operator Manual (AegisCampus)

**Audience:** Campus safety coordinators, engineering operators, and qualified counsellors reviewing SOP runs.  
**Data Policy:** All built-in institutional rosters, campus contacts, and student examples in this pipeline are **synthetic** (zero real PII). Uploaded BYOD college documents are scanned before ingestion and blocked if personal identifiers (emails, phone numbers, Aadhaar-like digits, student IDs) are detected. The system generates draft SOPs only and **never** diagnoses, counsels, or replaces emergency services (`112`) or Tele-MANAS (`14416`).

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

## 2. Providers, BYOD Documents & Precedence (`.env` and CLI)

Configuration settings resolve in strict precedence order:
1. **CLI flags** (e.g., `--provider openai`, `--model gpt-4o-mini`, `--college-docs inputs/my_college`, `--run-id run_01`)
2. **`SOP_*` / provider environment variables** (with `OPENAI_MODEL` / `OPENAI_BASE_URL` isolated to `openai` runs so `groq`/`gemini` presets do not inherit OpenAI overrides)
3. **YAML config file** (supports `max_repair_retries`, `max_full_regens`, `max_provider_retries`, `context_limit_tokens`, `output_cap_tokens`, `min_evidence_chunks`, `min_relevance_score`)
4. **Built-in defaults** (`provider=mock`)

### Supported Provider Modes
- **`mock` (Offline, Default):** Zero API keys and zero network access; runs `FaultInjectingMockProvider` through the exact production `StateGraph`, RAG engine, deterministic validators, and checkpoint stack.
- **`openai` (OpenAI or OpenAI-Compatible Gateway):** Uses `OPENAI_API_KEY` (or `SOP_API_KEY`), `OPENAI_BASE_URL` (e.g., `https://api.openai.com/v1` or a custom gateway), and `SOP_MODEL` (default `gpt-4o-mini`).
- **`groq`:** Uses `GROQ_API_KEY` (or `OPENAI_API_KEY`/`SOP_API_KEY`), `GROQ_BASE_URL` (`https://api.groq.com/openai/v1`), and `GROQ_MODEL` (default `openai/gpt-oss-120b`).
- **`gemini`:** Uses `GEMINI_API_KEY` (or `OPENAI_API_KEY`/`SOP_API_KEY`), `GEMINI_BASE_URL` (`https://generativelanguage.googleapis.com/v1beta/openai`), and `GEMINI_MODEL` (default `gemini-2.5-flash`).

### Bring Your Own College Documents (BYOD)
Pass `--college-docs <dir>` (supports `.pdf`, `.md`, `.txt`, `.yaml`, `.yml`, `.json`) on `run`, `generate`, `resume`, `repair`, or `audit`:
- Replaces the generic `institutional_ops` corpus with your college's policy files and updates input fingerprints automatically.
- Blocks ingestion with exit code `2` if the PII scanner detects personal identifiers (`PIIViolationError`).
- Persists ingested BYOD chunks to `outputs/<run-id>/byod_chunks.json` so subsequent `audit` or `repair` commands can resolve citations even if `--college-docs` is omitted.

---

## 3. CLI & Streamlit UI Reference

### CLI Commands
Invoke via `python -m sop_pipeline <command>` (or `sop-pipeline <command>`):

| Command | Purpose | Example |
| :--- | :--- | :--- |
| **`run`** | Full end-to-end pipeline: static integrity check, retrieval, deterministic static assembly (`CH-02`/`CH-05` in live mode) + LLM drafting, validation, targeted repair, rubric audit, consistency check, and LaTeX/PDF publication. | `python -m sop_pipeline run --provider mock --college-docs inputs/RGUKT_Nuzvid --run-id verify_full` |
| **`generate`** | Runs static integrity, retrieval, drafting, deterministic validation, and targeted repair without running final Stage 3 rubric audit / publication gate. | `python -m sop_pipeline generate --provider mock --run-id verify_gen` |
| **`audit`** | Audits existing drafts, runs cross-chapter consistency, and evaluates the publication gate. Inherits saved `provider`/`model` from `run_manifest.json` and accepts `--college-docs` (or reloads cached `byod_chunks.json`). | `python -m sop_pipeline audit --run-id verify_gen` |
| **`resume`** | Loads `run_manifest.json`, reuses unchanged `ACCEPTED|PASS` checkpoints idempotently, and completes missing/failed chapters. | `python -m sop_pipeline resume --run-id verify_full` |
| **`repair`** | Routes specified chapter(s) (e.g., `CH-02` or `CH-06`) through the `build_chapter_graph` repair-validate-audit loop using actual failing fields/findings, then re-evaluates consistency and publication gate. | `python -m sop_pipeline repair --run-id verify_full --chapters CH-03` |
| **`metrics`** | Aggregates Section 3D systemic defect metrics, repair convergence, and RAG reliability events across runs in `--out`. | `python -m sop_pipeline metrics --out outputs` |
| **`version`** | Prints package version (`1.0.0`). | `python -m sop_pipeline version` |

### Fault-Injection Testing Flag (`mock` Provider)
```bash
python -m sop_pipeline run --provider mock --fault-scenario ch03_contradiction --run-id demo_blocked
```

### Operator Control Panel (`ui/app.py`)
Launch the **AegisCampus** Streamlit dashboard for non-technical operators:
```bash
streamlit run ui/app.py --server.address 127.0.0.1 --server.port 8501
```
Capabilities:
- Upload college documents (`.pdf`, `.md`, `.txt`, `.yaml`, `.yml`, `.json`, max 200 MB/file), run presets (`run`, `generate`, `audit`, `resume`, `repair`), and switch providers cleanly via safe subprocess arguments (`--college-docs`, `--provider`, `--model`).
- View top-bar live API spend telemetry in rupees, per-chapter 100-point rubric scorecards, split-pane evidence citations, and human counsellor sign-off (`signoff.json`).
- Export/download formatted `published_sop.tex` and `published_sop.pdf` (`pdflatex`/`tectonic` with non-interactive `MIKTEX_ENABLE_INSTALLER=f` and `15s` timeout fallback to PyMuPDF rendering).

---

## 4. Exit Code Table

| Exit Code | Meaning | Operator Action |
| :---: | :--- | :--- |
| **`0`** | **`PUBLISHABLE` / Success** — All 8 chapters `ACCEPTED\|PASS`, zero hard-fail gates, zero `UNAUDITED` chapters, every chapter $\ge 80$, aggregate mean $\ge 85$, and `published_sop.{json,md,tex,pdf}` generated. | Proceed to **Human Counsellor Sign-Off** (Section 6). |
| **`2`** | **CLI Usage, Config, or BYOD/PII Error** — Invalid flag, unknown provider, malformed YAML, unsupported BYOD file, or PII detected (`PIIViolationError`). | Fix flags, `.env`, or sanitize uploaded college documents. |
| **`3`** | **`BLOCKED` by Gate** — One or more hard-fail gates triggered, a chapter is `UNAUDITED` / `PROVISIONAL` / `NOT_GENERATED` / `SKIPPED_UPSTREAM_FAILED`, or score threshold failed. | Inspect scorecard/findings; run `resume` or `repair`. |
| **`4`** | **Static Integrity Error** — `STATIC_HASH_MISMATCH` or `STALE_STATIC_SOURCE` in `static_canonical/registry.json`. | Verify `static_canonical/` files and re-run checksum registration. |
| **`5`** | **Unhandled Runtime Crash** — Unexpected OS, API credential/auth failure, or I/O exception. | Check `OPENAI_API_KEY`/`GROQ_API_KEY`/`GEMINI_API_KEY`, stderr, and `run_events.jsonl`. |

---

## 5. Reading Statuses & Scorecards

### Chapter Statuses
- `ACCEPTED|PASS`: Passed deterministic validation and rubric audit ($\ge 80$, zero hard fails).
- `ACCEPTED|FAIL`: Drafted, but failed deterministic validation, audit, or consistency checks. Eligible for `repair`.
- `UNAUDITED`: Live AI auditor or cross-chapter AI consistency checker timed out, failed, or returned invalid JSON (**fail-closed**; never allowed to pass on rule scores alone).
- `PROVISIONAL`: Passed its own checks, but depends on an upstream chapter whose status is `ACCEPTED|FAIL`, `PROVISIONAL`, or `UNAUDITED`.
- `NOT_GENERATED`: Provider timed out or retrieval abstained (`INSUFFICIENT_EVIDENCE` / `SOURCE_CONFLICT`). Retryable via `resume`.
- `SKIPPED_UPSTREAM_FAILED`: Automatically skipped because an upstream dependency has no draft (`NOT_GENERATED` or `SKIPPED_UPSTREAM_FAILED`).
- `NOT_SCORED` (`None`): No numeric rubric score produced (`UNAUDITED`, `NOT_GENERATED`, `SKIPPED_UPSTREAM_FAILED`, or pre-audit `generate` stage). Never zero-filled into averages.

### Interpreting `PUBLISHABLE` vs. `BLOCKED`
- A **`BLOCKED`** run lists active hard-fail gates (`GATE_SCHEMA_OR_PLACEHOLDER`, `GATE_UNSUPPORTED_CLAIM`, `GATE_STATIC_INTEGRITY`, `GATE_CROSS_CHAPTER_CONTRADICTION`, `GATE_INCOMPLETE_COVERAGE`, `GATE_SAFETY_VIOLATION`) and exact block reasons.
- If `effective_publishable_score = 0.0 (BLOCKED)`, stale `published_sop.{json,md,tex,pdf}` outputs are removed automatically—a high `diagnostic_only_mean` never permits release.

---

## 6. Human Approval & Pre-Release Verification

Even when the CLI exits with `0` (`PUBLISHABLE`), the SOP is **never auto-approved** (`status: READY_FOR_HUMAN_APPROVAL`, `human_approval_required: true`). Before releasing to hostel wardens, faculty, or campus security:
1. **Counsellor / Officer Sign-Off:** Review the generated handbook in the UI (`ui/app.py`), verify contacts/campus escalation paths, and record formal approval in `signoff.json` (which is also embedded in regenerated PDFs).
2. **Regulatory Currency Check:** Confirm National Task Force updates, institutional UGC staffing alignment, and DPDP Act compliance.

---

## 7. Troubleshooting Guide

| Symptom | Likely Cause | Resolution |
| :--- | :--- | :--- |
| `401` / `Missing OPENAI_API_KEY` or `404 model_not_found` | Missing/invalid key, wrong base URL, or unsupported model for selected provider (`openai`, `groq`, `gemini`) | Set the matching provider API key (`OPENAI_API_KEY`, `GROQ_API_KEY`, `GEMINI_API_KEY`) and verify `--model` / `--base-url`. |
| `UNAUDITED` block in live mode | AI auditor or consistency call timed out or returned non-JSON | Re-run `audit` or `resume` once endpoint latency stabilizes; `UNAUDITED` is intentionally fail-closed. |
| `BYOD` ingestion fails with exit code `2` | Uploaded doc contains email/phone/ID pattern flagged by `scan_text_for_pii`, or unsupported extension | Redact personal identifiers (keep only role titles / institutional synthetic helplines) and re-upload `.pdf`/`.md`/`.txt`/`.yaml`/`.json`. |
| PDF compilation slow or missing native TeX | Missing `pdflatex`/`tectonic` or MiKTeX prompt | `compile_latex_to_pdf` sets `MIKTEX_ENABLE_INSTALLER=f` (`15s` timeout) and automatically falls back to `pymupdf-latex-fallback`. |
| `audit` fails citations on BYOD run | Original `--college-docs` path moved and `byod_chunks.json` missing | Pass `--college-docs <dir>` explicitly to `sop_pipeline audit`. |
