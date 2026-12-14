"""Deterministic SHA-256 hashing and checkpoint fingerprinting."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


def sha256_bytes(data: bytes) -> str:
    """Compute hex SHA-256 of raw bytes."""
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    """Compute hex SHA-256 of a file with normalized LF line endings for cross-OS git-archive parity."""
    raw = path.read_bytes()
    if path.suffix.lower() in {".json", ".md", ".txt", ".yaml", ".yml"}:
        raw = raw.replace(b"\r\n", b"\n")
    return sha256_bytes(raw)


def sha256_json(payload: Any) -> str:
    """Compute deterministic hex SHA-256 of JSON-serializable data."""
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return sha256_bytes(encoded)


def compute_input_fingerprint(
    *,
    chapter_id: str,
    prompt_version: str,
    schema_version: str,
    provider: str,
    model: str,
    embedding_model: str,
    static_registry_hash: str,
    corpus_manifest_hash: str,
    upstream_hashes: dict[str, str],
    fault_scenario: str | None = None,
    college_docs_hashes: dict[str, str] | None = None,
) -> str:
    """Compute full checkpoint fingerprint for idempotent resume and staleness invalidation."""
    return sha256_json(
        {
            "chapter_id": chapter_id,
            "prompt_version": prompt_version,
            "schema_version": schema_version,
            "provider": provider,
            "model": model,
            "embedding_model": embedding_model,
            "static_registry_hash": static_registry_hash,
            "corpus_manifest_hash": corpus_manifest_hash,
            "college_docs_hashes": college_docs_hashes or {},
            "upstream_hashes": upstream_hashes,
            "fault_scenario": fault_scenario or "",
        }
    )
