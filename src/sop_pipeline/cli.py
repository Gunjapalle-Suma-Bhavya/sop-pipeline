"""Typer CLI entrypoint supporting run, generate, audit, resume, and repair modes."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.table import Table

from sop_pipeline import __version__
from sop_pipeline.config import ConfigError, load_config
from sop_pipeline.engine import SOPPipelineRunner, aggregate_run_metrics
from sop_pipeline.models import RunManifest

app = typer.Typer(help="Mental Wellness Crisis Response SOP Pipeline CLI")
console = Console()


def _render_report(manifest: RunManifest) -> None:
    banner_color = "green" if manifest.overall_status == "PUBLISHABLE" else "red"
    console.print(f"\n[bold {banner_color}]STATUS: {manifest.overall_status}[/bold {banner_color}]")
    if manifest.active_hard_fail_gates:
        console.print(
            "[red]ACTIVE HARD-FAIL GATES:[/red] "
            + ", ".join(g.value for g in manifest.active_hard_fail_gates)
        )
    if manifest.block_reasons:
        for reason in manifest.block_reasons:
            console.print(f"  - {reason}")

    table = Table(title=f"SOP Scorecard (run_id={manifest.run_id})")
    table.add_column("Chapter")
    table.add_column("Status")
    table.add_column("Score", justify="right")
    table.add_column("Gates / Notes")

    for cid, cp in sorted(manifest.chapters.items()):
        score_str = (
            f"{cp.audit.rubric.total_score:.1f}"
            if cp.audit and cp.audit.scored and cp.audit.rubric
            else "NOT_SCORED"
        )
        notes = ", ".join(g.value for g in cp.audit.hard_fail_gates) if cp.audit else ""
        table.add_row(cid, cp.status.value, score_str, notes)

    console.print(table)
    console.print(
        f"effective_publishable_score={manifest.effective_publishable_score} | "
        f"diagnostic_only_mean={manifest.diagnostic_only_mean} | "
        f"min_chapter_score={manifest.min_chapter_score}"
    )


def _exec_mode(
    *,
    mode: str,
    provider: Optional[str],
    model: Optional[str] = None,
    base_url: Optional[str] = None,
    run_id: Optional[str] = None,
    out: Optional[Path] = None,
    fault_scenario: Optional[str] = None,
    config_file: Optional[Path] = None,
    chapters: Optional[str] = None,
) -> None:
    try:
        cfg = load_config(
            yaml_path=config_file,
            cli_overrides={
                "provider": provider,
                "model": model,
                "base_url": base_url,
                "run_id": run_id,
                "output_dir": out,
                "fault_scenario": fault_scenario,
            },
        )
    except ConfigError as exc:
        console.print(f"[red]Configuration error:[/red] {exc}")
        raise typer.Exit(2)

    try:
        runner = SOPPipelineRunner(cfg)
        target_list = [c.strip() for c in chapters.split(",") if c.strip()] if chapters else None
        manifest, code = runner.execute(mode=mode, target_chapters=target_list)
        _render_report(manifest)
        raise typer.Exit(code)
    except typer.Exit:
        raise
    except Exception as exc:
        console.print(f"[red]Runtime crash:[/red] {exc}")
        raise typer.Exit(5)


@app.command()
def run(
    provider: Optional[str] = typer.Option(None, "--provider", help="mock or openai (OpenAI-compatible API)"),
    model: Optional[str] = typer.Option(None, "--model", help="Model name for OpenAI-compatible endpoint"),
    base_url: Optional[str] = typer.Option(None, "--base-url", help="Custom OpenAI-compatible base URL"),
    run_id: Optional[str] = typer.Option(None, "--run-id", help="Run identifier"),
    out: Optional[Path] = typer.Option(None, "--out", help="Output base directory"),
    fault_scenario: Optional[str] = typer.Option(None, "--fault-scenario", help="Deterministic mock fault plan"),
    config_file: Optional[Path] = typer.Option(None, "--config", help="Optional YAML config file"),
) -> None:
    """Run full generation, deterministic validation, rubric audit, consistency check, and publish gate."""
    _exec_mode(
        mode="run",
        provider=provider,
        model=model,
        base_url=base_url,
        run_id=run_id,
        out=out,
        fault_scenario=fault_scenario,
        config_file=config_file,
    )


@app.command()
def generate(
    provider: Optional[str] = typer.Option(None, "--provider", help="mock or openai"),
    model: Optional[str] = typer.Option(None, "--model"),
    base_url: Optional[str] = typer.Option(None, "--base-url"),
    run_id: Optional[str] = typer.Option(None, "--run-id"),
    out: Optional[Path] = typer.Option(None, "--out"),
    fault_scenario: Optional[str] = typer.Option(None, "--fault-scenario"),
    config_file: Optional[Path] = typer.Option(None, "--config"),
) -> None:
    """Generate and deterministically validate chapters without final rubric audit."""
    _exec_mode(
        mode="generate",
        provider=provider,
        model=model,
        base_url=base_url,
        run_id=run_id,
        out=out,
        fault_scenario=fault_scenario,
        config_file=config_file,
    )


@app.command()
def audit(
    run_id: Optional[str] = typer.Option(None, "--run-id"),
    out: Optional[Path] = typer.Option(None, "--out"),
    config_file: Optional[Path] = typer.Option(None, "--config"),
) -> None:
    """Audit existing generated chapters, run consistency checks, and evaluate publish gate."""
    _exec_mode(
        mode="audit",
        provider=None,
        run_id=run_id,
        out=out,
        fault_scenario=None,
        config_file=config_file,
    )


@app.command()
def resume(
    provider: Optional[str] = typer.Option(None, "--provider", help="mock or openai"),
    model: Optional[str] = typer.Option(None, "--model"),
    base_url: Optional[str] = typer.Option(None, "--base-url"),
    run_id: Optional[str] = typer.Option(None, "--run-id"),
    out: Optional[Path] = typer.Option(None, "--out"),
    fault_scenario: Optional[str] = typer.Option(None, "--fault-scenario"),
    config_file: Optional[Path] = typer.Option(None, "--config"),
) -> None:
    """Resume an interrupted run, skipping valid unchanged checkpoints idempotently."""
    _exec_mode(
        mode="resume",
        provider=provider,
        model=model,
        base_url=base_url,
        run_id=run_id,
        out=out,
        fault_scenario=fault_scenario,
        config_file=config_file,
    )


@app.command()
def repair(
    chapters: str = typer.Option(..., "--chapters", help="Comma-separated chapter IDs to repair, e.g. CH-02"),
    provider: Optional[str] = typer.Option(None, "--provider", help="mock or openai"),
    model: Optional[str] = typer.Option(None, "--model"),
    base_url: Optional[str] = typer.Option(None, "--base-url"),
    run_id: Optional[str] = typer.Option(None, "--run-id"),
    out: Optional[Path] = typer.Option(None, "--out"),
    fault_scenario: Optional[str] = typer.Option(None, "--fault-scenario"),
    config_file: Optional[Path] = typer.Option(None, "--config"),
) -> None:
    """Run targeted repair on specific chapters and re-evaluate consistency and publish gate."""
    _exec_mode(
        mode="repair",
        provider=provider,
        model=model,
        base_url=base_url,
        run_id=run_id,
        out=out,
        fault_scenario=fault_scenario,
        config_file=config_file,
        chapters=chapters,
    )


@app.command()
def metrics(
    out: Path = typer.Option(Path("outputs"), "--out", help="Outputs base directory containing runs"),
    as_json: bool = typer.Option(False, "--json", help="Print raw JSON telemetry summary"),
) -> None:
    """Aggregate Section 3D systemic defect metrics across runs in --out."""
    summary = aggregate_run_metrics(out)
    if as_json:
        typer.echo(json.dumps(summary, indent=2))
        raise typer.Exit(0)

    console.print(f"\n[bold]SOP Pipeline Telemetry (total_runs={summary['total_runs']})[/bold]")
    console.print(f"Status counts: {summary['status_counts']}")
    console.print(f"Repair convergence: {summary['repair_convergence']}")
    console.print(f"RAG & reliability events: {summary['rag_and_reliability_events']}")

    if summary["chapter_stats"]:
        tbl = Table(title="Chapter Failure & Continuation Summary")
        tbl.add_column("Chapter")
        tbl.add_column("Total", justify="right")
        tbl.add_column("Passed", justify="right")
        tbl.add_column("Failed", justify="right")
        tbl.add_column("NotGen", justify="right")
        tbl.add_column("SkipUp", justify="right")
        tbl.add_column("FailRate", justify="right")
        for cid, st in summary["chapter_stats"].items():
            tbl.add_row(
                cid,
                str(st["total"]),
                str(st["passed"]),
                str(st["failed"]),
                str(st["not_generated"]),
                str(st["skipped_upstream"]),
                f"{st['failure_rate']:.2%}",
            )
        console.print(tbl)

    if summary["prioritized_actions"]:
        console.print(f"Prioritized defects (severity * freq): {summary['prioritized_actions']}")
    raise typer.Exit(0)


@app.command()
def version() -> None:
    """Print package version."""
    typer.echo(__version__)


if __name__ == "__main__":
    app()
