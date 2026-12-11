"""Pipeline orchestration, static integrity, token budgeting, and 100-run telemetry."""

from .orchestrator import SOPPipelineRunner, build_chapter_graph, make_provider
from .static_integrity import StaticIntegrityError, verify_static_registry
from .telemetry import aggregate_run_metrics
from .token_budgeter import count_tokens, select_evidence_within_budget

__all__ = [
    "SOPPipelineRunner",
    "StaticIntegrityError",
    "aggregate_run_metrics",
    "build_chapter_graph",
    "count_tokens",
    "make_provider",
    "select_evidence_within_budget",
    "verify_static_registry",
]
