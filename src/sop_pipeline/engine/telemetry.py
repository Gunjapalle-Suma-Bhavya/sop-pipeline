"""100-run systemic defect metrics aggregator (Section 3D)."""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

from sop_pipeline.models import ChapterStatus, RunManifest

PAIR_RE = re.compile(r"\b(CH-\d{2})\b")

GATE_SEVERITY: dict[str, int] = {
    "GATE_SAFETY_VIOLATION": 10,
    "GATE_STATIC_INTEGRITY": 10,
    "GATE_CROSS_CHAPTER_CONTRADICTION": 9,
    "GATE_UNSUPPORTED_CLAIM": 8,
    "GATE_SCHEMA_OR_PLACEHOLDER": 7,
    "GATE_INCOMPLETE_COVERAGE": 6,
}


def aggregate_run_metrics(outputs_dir: Path) -> dict[str, Any]:
    """Aggregate run_manifest.json and run_events.jsonl across all runs in outputs_dir."""
    outputs_dir = Path(outputs_dir)
    manifest_paths = sorted(outputs_dir.glob("*/run_manifest.json"))

    status_counts: Counter[str] = Counter()
    gate_counts: Counter[str] = Counter()
    chapter_totals: dict[str, Counter[str]] = {}
    field_failures: Counter[str] = Counter()
    repair_conv: Counter[str] = Counter(
        {
            "passed_initial": 0,
            "retry_1_success": 0,
            "retry_2_success": 0,
            "full_regen_success": 0,
            "exhausted": 0,
        }
    )
    model_stats: dict[str, Counter[str]] = {}
    event_counts: Counter[str] = Counter()
    contradiction_pairs: Counter[str] = Counter()

    for mp in manifest_paths:
        try:
            manifest = RunManifest.model_validate_json(mp.read_text(encoding="utf-8"))
        except Exception:
            continue

        status_counts[manifest.overall_status] += 1
        for g in manifest.active_hard_fail_gates:
            gate_counts[g.value] += 1

        mp_key = f"{manifest.provider}|{manifest.model}|{manifest.prompt_version}"
        m_counter = model_stats.setdefault(mp_key, Counter())
        m_counter["runs"] += 1
        if manifest.overall_status != "PUBLISHABLE":
            m_counter["blocked"] += 1

        for cid, cp in manifest.chapters.items():
            c_counter = chapter_totals.setdefault(cid, Counter())
            c_counter["total"] += 1
            if cp.status == ChapterStatus.ACCEPTED_PASS:
                c_counter["passed"] += 1
            elif cp.status in {ChapterStatus.ACCEPTED_FAIL, ChapterStatus.STATIC_FAIL, ChapterStatus.UNAUDITED}:
                c_counter["failed"] += 1
            elif cp.status == ChapterStatus.NOT_GENERATED:
                c_counter["not_generated"] += 1
            elif cp.status == ChapterStatus.SKIPPED_UPSTREAM_FAILED:
                c_counter["skipped_upstream"] += 1

            # Repair convergence & field-level failure tracking
            if cp.attempts:
                for att in cp.attempts:
                    for fpath in att.repaired_fields:
                        field_failures[f"{cid}.{fpath}"] += 1

                if cp.status == ChapterStatus.ACCEPTED_PASS:
                    targeted = [a for a in cp.attempts if a.kind == "targeted_repair"]
                    regens = [a for a in cp.attempts if a.kind == "full_regen"]
                    if not targeted and not regens:
                        repair_conv["passed_initial"] += 1
                    elif len(targeted) == 1 and not regens:
                        repair_conv["retry_1_success"] += 1
                    elif len(targeted) >= 2 and not regens:
                        repair_conv["retry_2_success"] += 1
                    else:
                        repair_conv["full_regen_success"] += 1
                elif cp.status == ChapterStatus.ACCEPTED_FAIL:
                    repair_conv["exhausted"] += 1

        for conflict_msg in manifest.consistency_conflicts:
            cids = sorted(set(PAIR_RE.findall(conflict_msg)))
            if len(cids) >= 2:
                contradiction_pairs[f"{cids[0]}<->{cids[1]}"] += 1
            elif len(cids) == 1:
                contradiction_pairs[f"CH-01<->{cids[0]}"] += 1

        # Scan paired run_events.jsonl
        events_file = mp.parent / "run_events.jsonl"
        if events_file.exists():
            for line in events_file.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                try:
                    ev = json.loads(line)
                    event_counts[str(ev.get("event", "UNKNOWN"))] += 1
                except json.JSONDecodeError:
                    continue

    chapter_summary: dict[str, dict[str, Any]] = {}
    for cid, cnt in sorted(chapter_totals.items()):
        total = cnt["total"] or 1
        bad = cnt["failed"] + cnt["not_generated"]
        chapter_summary[cid] = {
            "total": cnt["total"],
            "passed": cnt["passed"],
            "failed": cnt["failed"],
            "not_generated": cnt["not_generated"],
            "skipped_upstream": cnt["skipped_upstream"],
            "failure_rate": round(bad / total, 4),
        }

    model_summary = {
        k: {
            "runs": v["runs"],
            "blocked": v["blocked"],
            "blocked_rate": round(v["blocked"] / (v["runs"] or 1), 4),
        }
        for k, v in sorted(model_stats.items())
    }

    prioritized = sorted(
        [
            {
                "gate": gate,
                "frequency": freq,
                "severity": GATE_SEVERITY.get(gate, 5),
                "priority_score": GATE_SEVERITY.get(gate, 5) * freq,
            }
            for gate, freq in gate_counts.items()
        ],
        key=lambda row: (-row["priority_score"], -row["frequency"], row["gate"]),
    )

    return {
        "total_runs": len(manifest_paths),
        "status_counts": dict(status_counts),
        "gate_counts": dict(gate_counts),
        "chapter_stats": chapter_summary,
        "field_failure_counts": dict(field_failures.most_common(20)),
        "repair_convergence": dict(repair_conv),
        "model_prompt_breakdown": model_summary,
        "rag_and_reliability_events": {
            "INSUFFICIENT_EVIDENCE": event_counts["INSUFFICIENT_EVIDENCE"],
            "SOURCE_CONFLICT": event_counts["SOURCE_CONFLICT"],
            "PROMPT_INJECTION_QUARANTINED": event_counts["PROMPT_INJECTION_QUARANTINED"],
            "TRUNCATION_DETECTED": event_counts["TRUNCATION_DETECTED"],
            "PROVIDER_TIMEOUT": event_counts["PROVIDER_TIMEOUT"],
            "CHECKPOINT_REUSED": event_counts["CHECKPOINT_REUSED"],
        },
        "contradiction_pairs": dict(contradiction_pairs),
        "prioritized_actions": prioritized,
    }
