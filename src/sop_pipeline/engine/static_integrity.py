"""Deterministic static canonical verification against registry.json SHA-256 checksums."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from sop_pipeline.utils import sha256_file

SEMVER_RE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")


class StaticIntegrityError(RuntimeError):
    """Raised when static canonical files fail SHA-256, existence, or SemVer checks."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


def verify_static_registry(static_dir: Path) -> tuple[str, dict[str, dict[str, Any]]]:
    """
    Verify all static canonical files against registry.json.

    Returns (registry_sha256, loaded_payloads_by_chapter_id).
    """
    registry_path = static_dir / "registry.json"
    if not registry_path.exists():
        raise StaticIntegrityError("STALE_STATIC_SOURCE", f"Missing registry.json at {registry_path}")

    registry_hash = sha256_file(registry_path)
    registry = json.loads(registry_path.read_text(encoding="utf-8"))
    files_map = registry.get("files", {})
    if not files_map:
        raise StaticIntegrityError("STALE_STATIC_SOURCE", "registry.json contains no static entries.")

    loaded: dict[str, dict[str, Any]] = {}
    for cid, meta in files_map.items():
        fname = meta.get("filename", "")
        fpath = static_dir / fname
        if not fpath.exists():
            raise StaticIntegrityError("STALE_STATIC_SOURCE", f"Missing static file {fpath}")

        actual_hash = sha256_file(fpath)
        expected_hash = meta.get("sha256", "")
        if actual_hash != expected_hash:
            raise StaticIntegrityError(
                "STATIC_HASH_MISMATCH",
                f"{cid} ({fname}) hash mismatch: expected {expected_hash}, got {actual_hash}",
            )

        data = json.loads(fpath.read_text(encoding="utf-8"))
        file_ver = str(data.get("version", ""))
        reg_ver = str(meta.get("version", ""))
        if not SEMVER_RE.match(file_ver) or file_ver != reg_ver or file_ver.startswith("0.0."):
            raise StaticIntegrityError(
                "STALE_STATIC_SOURCE",
                f"{cid} ({fname}) invalid or stale SemVer: file={file_ver}, registry={reg_ver}",
            )

        data["_sha256"] = actual_hash
        loaded[cid] = data

    return registry_hash, loaded
