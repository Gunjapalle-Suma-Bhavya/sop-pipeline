# AI Interaction Disclosure Log

This project was developed with AI engineering assistance (Antigravity / Gemini and Claude documentation references).

## Exported Transcripts
- [`session_01_audit_and_ui.md`](session_01_audit_and_ui.md) — Pipeline audit-repair loop, mandatory live auditing, `UNAUDITED` fail-closed handling, rule priority, Streamlit UI, BYOD college document ingestion, and engineering review.
- [`session_02_root_cause_and_pdf.md`](session_02_root_cause_and_pdf.md) — Design reconciliation, PyMuPDF PDF ingestion, `recall@5` benchmark, root-cause repairs, and LaTeX/PDF generation.
- [`session_03_p0_p1_p2_and_release.md`](session_03_p0_p1_p2_and_release.md) — Live UI runs, RGUKT BYOD campus playbook generation, P0/P1/P2 stabilization, and release verification.

## Hygiene & Verification Guarantees
- **Synthetic Data Guarantee:** All institutional rosters, campus contacts, and student crisis examples are 100% synthetic (zero real PII).
- **Secret Hygiene:** No API keys, tokens, or credentials are stored in this repository or log directory (sanitized and verified by `test_no_api_keys_in_repo_or_ai_interaction_log`).
- **Verification Scope:** All automated tests and CLI mock runs were executed deterministically offline using `FaultInjectingMockProvider` and mocked HTTP transports.
