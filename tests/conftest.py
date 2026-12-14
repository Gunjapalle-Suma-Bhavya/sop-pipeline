"""Shared pytest fixtures copying synthetic knowledge_base and static_canonical safely."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from sop_pipeline.config import SOPConfig

PROJECT_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def isolated_env(tmp_path: Path) -> SOPConfig:
    """Create an isolated temporary copy of static_canonical and knowledge_base."""
    kb_dst = tmp_path / "knowledge_base"
    st_dst = tmp_path / "static_canonical"
    out_dst = tmp_path / "outputs"
    shutil.copytree(
        PROJECT_ROOT / "knowledge_base",
        kb_dst,
        ignore=shutil.ignore_patterns(".chroma"),
    )
    shutil.copytree(PROJECT_ROOT / "static_canonical", st_dst)
    return SOPConfig(
        provider="mock",
        output_dir=out_dst,
        run_id="test_run",
        knowledge_base_dir=kb_dst,
        static_dir=st_dst,
    )
