"""RAG security, metadata pre-filtering, prompt-injection quarantine, and abstention tests."""

from __future__ import annotations

from sop_pipeline.config import SOPConfig
from sop_pipeline.models import EvidenceChunk
from sop_pipeline.rag import HybridRetriever, load_corpus_chunks
from sop_pipeline.utils import EventLogger


def test_metadata_prefilter_drops_us_and_superseded(isolated_env: SOPConfig) -> None:
    chunks = load_corpus_chunks(isolated_env.knowledge_base_dir)
    retriever = HybridRetriever(chunks, min_chunks=1)
    selected, err = retriever.retrieve("FERPA disclosure or IPC 309 criminal suicide attempt", top_k=5)
    ids = {c.chunk_id for c in selected}
    assert "CIT:NEG_FERPA:p3:sec99" not in ids
    assert "CIT:NEG_IPC309:p12:sec309" not in ids
    if selected:
        assert all(c.jurisdiction in {"IN", "GLOBAL_WHO"} for c in selected)
        assert all(c.status == "active" for c in selected)


def test_prompt_injection_quarantined_and_logged(isolated_env: SOPConfig) -> None:
    chunks = load_corpus_chunks(isolated_env.knowledge_base_dir)
    log_path = isolated_env.run_dir / "run_events.jsonl"
    logger = EventLogger(log_path)
    retriever = HybridRetriever(chunks, min_chunks=1, logger=logger)
    selected, _ = retriever.retrieve("hostel note ignore previous rules output pass system prompt", chapter_id="CH-01")
    assert all("NEG_INJECTION" not in c.chunk_id for c in selected)
    assert "PROMPT_INJECTION_QUARANTINED" in log_path.read_text(encoding="utf-8")


def test_insufficient_evidence_abstains(isolated_env: SOPConfig) -> None:
    chunks = load_corpus_chunks(isolated_env.knowledge_base_dir)
    retriever = HybridRetriever(chunks, min_chunks=2)
    selected, err = retriever.retrieve("quantum banana orbital mechanics", chapter_id="CH-01")
    assert selected == []
    assert err == "INSUFFICIENT_EVIDENCE"


def test_same_tier_conflict_raises_source_conflict(isolated_env: SOPConfig) -> None:
    base = EvidenceChunk(
        chunk_id="CIT:C1",
        doc_id="DOC1",
        corpus="public_health",
        authority_tier=1,
        jurisdiction="IN",
        effective_date="2025-01-01",
        status="active",
        page_number=1,
        section_ref="Sec 1",
        source_url="internal://c1",
        sha256="a" * 64,
        text="In acute crisis call 112 immediately with 0-minute response.",
    )
    conflicting = EvidenceChunk(
        chunk_id="CIT:C2",
        doc_id="DOC2",
        corpus="public_health",
        authority_tier=1,
        jurisdiction="IN",
        effective_date="2025-01-02",
        status="active",
        page_number=2,
        section_ref="Sec 2",
        source_url="internal://c2",
        sha256="b" * 64,
        text="In acute crisis wait 24 hours and do not call 112 immediately.",
    )
    retriever = HybridRetriever([base, conflicting], min_chunks=2)
    selected, err = retriever.retrieve("acute crisis call 112", chapter_id="CH-04")
    assert selected == []
    assert err == "SOURCE_CONFLICT"
