"""Configuration management with precedence: CLI flags > SOP_* env vars > YAML > defaults."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv


class ConfigError(ValueError):
    """Raised when configuration or CLI flags are invalid."""


def _default_project_root() -> Path:
    return Path(__file__).resolve().parents[2]


@dataclass
class SOPConfig:
    """Resolved runtime configuration."""

    provider: str = "mock"
    model: str = "gpt-4o-mini"
    base_url: str = "https://api.openai.com/v1"
    embedding_model: str = "text-embedding-3-small"
    output_dir: Path = field(default_factory=lambda: Path("outputs"))
    run_id: str = "run1"
    knowledge_base_dir: Path = field(default_factory=lambda: _default_project_root() / "knowledge_base")
    static_dir: Path = field(default_factory=lambda: _default_project_root() / "static_canonical")
    college_docs_dir: Path | None = None
    fault_scenario: str | None = None
    prompt_version: str = "v1.0"
    schema_version: str = "v1.0"
    max_repair_retries: int = 2
    max_full_regens: int = 1
    max_provider_retries: int = 3
    context_limit_tokens: int = 8192
    output_cap_tokens: int = 1500
    min_evidence_chunks: int = 2
    min_relevance_score: float = 0.01

    @property
    def run_dir(self) -> Path:
        return self.output_dir / self.run_id


def load_config(
    *,
    yaml_path: Path | None = None,
    cli_overrides: dict[str, Any] | None = None,
) -> SOPConfig:
    """Resolve configuration following precedence: CLI > SOP_* env > YAML > defaults."""
    load_dotenv(override=False)
    cfg_dict: dict[str, Any] = {}

    if yaml_path is not None:
        if not yaml_path.exists():
            raise ConfigError(f"YAML config file not found: {yaml_path}")
        try:
            loaded = yaml.safe_load(yaml_path.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as exc:
            raise ConfigError(f"Invalid YAML config: {exc}") from exc
        if not isinstance(loaded, dict):
            raise ConfigError("YAML config root must be a mapping.")
        cfg_dict.update(loaded)

    resolved_provider = (
        (cli_overrides or {}).get("provider")
        or os.getenv("SOP_PROVIDER")
        or cfg_dict.get("provider")
        or "mock"
    )
    use_openai_env = resolved_provider == "openai"

    env_map = {
        "provider": os.getenv("SOP_PROVIDER"),
        "model": (os.getenv("SOP_MODEL") or os.getenv("OPENAI_MODEL")) if use_openai_env else None,
        "base_url": (os.getenv("SOP_BASE_URL") or os.getenv("OPENAI_BASE_URL")) if use_openai_env else os.getenv("SOP_BASE_URL"),
        "embedding_model": os.getenv("SOP_EMBEDDING_MODEL") or os.getenv("OPENAI_EMBEDDING_MODEL"),
        "output_dir": os.getenv("SOP_OUTPUT_DIR"),
        "run_id": os.getenv("SOP_RUN_ID"),
        "college_docs_dir": os.getenv("SOP_COLLEGE_DOCS"),
        "fault_scenario": os.getenv("SOP_FAULT_SCENARIO"),
        "prompt_version": os.getenv("SOP_PROMPT_VERSION"),
    }
    for k, v in env_map.items():
        if v is not None and v != "":
            cfg_dict[k] = v

    if cli_overrides:
        for k, v in cli_overrides.items():
            if v is not None:
                cfg_dict[k] = v

    defaults = SOPConfig()
    raw_college_docs = cfg_dict.get("college_docs_dir", defaults.college_docs_dir)
    merged: dict[str, Any] = {
        "provider": cfg_dict.get("provider", defaults.provider),
        "model": cfg_dict.get("model", defaults.model),
        "base_url": cfg_dict.get("base_url", defaults.base_url),
        "embedding_model": cfg_dict.get("embedding_model", defaults.embedding_model),
        "output_dir": Path(cfg_dict.get("output_dir", defaults.output_dir)),
        "run_id": cfg_dict.get("run_id", defaults.run_id),
        "knowledge_base_dir": Path(cfg_dict.get("knowledge_base_dir", defaults.knowledge_base_dir)),
        "static_dir": Path(cfg_dict.get("static_dir", defaults.static_dir)),
        "college_docs_dir": Path(raw_college_docs) if raw_college_docs else None,
        "fault_scenario": cfg_dict.get("fault_scenario", defaults.fault_scenario),
        "prompt_version": cfg_dict.get("prompt_version", defaults.prompt_version),
        "schema_version": cfg_dict.get("schema_version", defaults.schema_version),
        "max_repair_retries": int(cfg_dict.get("max_repair_retries", defaults.max_repair_retries)),
        "max_full_regens": int(cfg_dict.get("max_full_regens", defaults.max_full_regens)),
        "max_provider_retries": int(cfg_dict.get("max_provider_retries", defaults.max_provider_retries)),
        "context_limit_tokens": int(cfg_dict.get("context_limit_tokens", defaults.context_limit_tokens)),
        "output_cap_tokens": int(cfg_dict.get("output_cap_tokens", defaults.output_cap_tokens)),
        "min_evidence_chunks": int(cfg_dict.get("min_evidence_chunks", defaults.min_evidence_chunks)),
        "min_relevance_score": float(cfg_dict.get("min_relevance_score", defaults.min_relevance_score)),
    }

    if merged["provider"] not in {"mock", "openai", "groq", "gemini"}:
        raise ConfigError(
            f"Unsupported provider '{merged['provider']}'. Choose mock, openai, groq, or gemini."
        )

    return SOPConfig(**merged)
