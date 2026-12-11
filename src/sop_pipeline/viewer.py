"""Optional read-only Streamlit scorecard viewer (never modifies or auto-approves SOP runs)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from sop_pipeline.engine import aggregate_run_metrics
from sop_pipeline.models import RunManifest


def list_run_ids(outputs_dir: Path) -> list[str]:
    """Return sorted run IDs that contain a run_manifest.json."""
    outputs_dir = Path(outputs_dir)
    if not outputs_dir.exists():
        return []
    return sorted(p.parent.name for p in outputs_dir.glob("*/run_manifest.json"))


def load_run_manifest(outputs_dir: Path, run_id: str) -> RunManifest:
    """Load and validate a RunManifest in read-only mode."""
    manifest_path = Path(outputs_dir) / run_id / "run_manifest.json"
    return RunManifest.model_validate_json(manifest_path.read_text(encoding="utf-8"))


def build_scorecard_rows(manifest: RunManifest) -> list[dict[str, Any]]:
    """Build explicit chapter scorecard rows preserving NOT_SCORED for missing/skipped chapters."""
    rows: list[dict[str, Any]] = []
    for cid, cp in sorted(manifest.chapters.items()):
        rubric = cp.audit.rubric if cp.audit and cp.audit.scored else None
        rows.append(
            {
                "chapter_id": cid,
                "status": cp.status.value,
                "provisional": cp.provisional,
                "total_score": rubric.total_score if rubric else "NOT_SCORED",
                "schema_15": rubric.schema_completeness.score if rubric else "NOT_SCORED",
                "legal_25": rubric.legal_accuracy.score if rubric else "NOT_SCORED",
                "safety_20": rubric.clinical_safety.score if rubric else "NOT_SCORED",
                "evidence_15": rubric.evidence_integrity.score if rubric else "NOT_SCORED",
                "static_10": rubric.static_fidelity.score if rubric else "NOT_SCORED",
                "consistency_10": rubric.cross_chapter_consistency.score if rubric else "NOT_SCORED",
                "clarity_5": rubric.operational_clarity.score if rubric else "NOT_SCORED",
                "hard_fail_gates": ", ".join(g.value for g in cp.audit.hard_fail_gates) if cp.audit else "",
                "attempts": len(cp.attempts),
            }
        )
    return rows


def render_streamlit_app(default_outputs_dir: Path = Path("outputs")) -> None:
    """Render the read-only Streamlit scorecard dashboard."""
    import streamlit as st

    st.set_page_config(page_title="SOP Crisis Pipeline Viewer", layout="wide")
    st.title("Mental Wellness Crisis Response SOP — Read-Only Scorecard Viewer")
    st.caption("Read-only diagnostic viewer. Output is never auto-approved; counsellor sign-off is mandatory.")

    out_input = st.sidebar.text_input("Outputs directory", value=str(default_outputs_dir))
    outputs_dir = Path(out_input)
    run_ids = list_run_ids(outputs_dir)

    if not run_ids:
        st.warning(f"No runs found in `{outputs_dir}`. Run `python -m sop_pipeline run --provider mock` first.")
        return

    selected_run = st.sidebar.selectbox("Select Run ID", run_ids)
    manifest = load_run_manifest(outputs_dir, selected_run)

    # Top-level gate banner (never conceal failures behind averages)
    if manifest.overall_status == "PUBLISHABLE":
        st.success("STATUS: PUBLISHABLE (Ready for Human Counsellor Sign-Off)")
    else:
        gates_str = ", ".join(g.value for g in manifest.active_hard_fail_gates) or "NONE"
        st.error(f"STATUS: {manifest.overall_status} | ACTIVE HARD-FAIL GATES: {gates_str}")
        if manifest.block_reasons:
            with st.expander("Block Reasons & Consistency Conflicts", expanded=True):
                for reason in manifest.block_reasons:
                    st.write(f"- {reason}")

    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Effective Publishable Score", f"{manifest.effective_publishable_score:.1f}")
    col2.metric(
        "Diagnostic Mean (Evaluated Only)",
        f"{manifest.diagnostic_only_mean:.2f}" if manifest.diagnostic_only_mean is not None else "N/A",
    )
    col3.metric(
        "Minimum Chapter Score",
        f"{manifest.min_chapter_score:.1f}" if manifest.min_chapter_score is not None else "N/A",
    )
    col4.metric("Provider / Model", f"{manifest.provider} / {manifest.model}")

    st.subheader("Chapter Rubric Scorecard")
    st.dataframe(build_scorecard_rows(manifest), use_container_width=True)

    st.subheader("Chapter Drafts & Attempt History")
    for cid, cp in sorted(manifest.chapters.items()):
        with st.expander(f"{cid} — {cp.status.value} (attempts={len(cp.attempts)})"):
            st.code(f"input_fingerprint={cp.input_fingerprint}")
            if cp.errors:
                st.write("**Errors:**", cp.errors)
            if cp.draft is not None:
                st.write("**Summary:**", cp.draft.summary)
                st.json([s.model_dump(mode="json") for s in cp.draft.steps])
            else:
                st.info("No validated draft stored (NOT_GENERATED / SKIPPED / SCHEMA_FAIL).")

    st.subheader("Multi-Run Systemic Defect Telemetry (Section 3D)")
    telemetry = aggregate_run_metrics(outputs_dir)
    tcol1, tcol2 = st.columns(2)
    tcol1.json({"total_runs": telemetry["total_runs"], "status_counts": telemetry["status_counts"], "repair_convergence": telemetry["repair_convergence"]})
    tcol2.json({"rag_and_reliability_events": telemetry["rag_and_reliability_events"], "prioritized_actions": telemetry["prioritized_actions"]})


if __name__ == "__main__":
    render_streamlit_app()
