"""Tests for ChromaDB + /v1/embeddings dense index, PyMuPDF ingestion, and recall@5 benchmark."""

from __future__ import annotations

import json
import math
from pathlib import Path

import httpx
import pymupdf

from sop_pipeline.config import SOPConfig
from sop_pipeline.rag import (
    ChromaDenseIndex,
    HybridRetriever,
    OpenAIEmbeddingClient,
    evaluate_rag,
    ingest_pdf_into_kb,
    load_corpus_chunks,
)


def _deterministic_vec(text: str, dims: int = 8) -> list[float]:
    vec = [0.0] * dims
    for tok in text.lower().split():
        idx = sum(ord(ch) for ch in tok) % dims
        vec[idx] += 1.0
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def test_chroma_dense_index_persists_records_model_and_fuses_rrf(isolated_env: SOPConfig) -> None:
    embed_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal embed_calls
        embed_calls += 1
        body = json.loads(request.content.decode("utf-8"))
        inputs = body["input"]
        data = [{"index": i, "embedding": _deterministic_vec(t)} for i, t in enumerate(inputs)]
        return httpx.Response(200, json={"data": data})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    embedder = OpenAIEmbeddingClient(
        model="text-embedding-3-small",
        api_key="sk-test-embed",
        base_url="https://credits.example.invalid/v1",
        http_client=client,
    )
    chroma_dir = isolated_env.knowledge_base_dir / ".chroma"
    index = ChromaDenseIndex(chroma_dir, embedder)

    chunks = load_corpus_chunks(isolated_env.knowledge_base_dir)
    retriever = HybridRetriever(chunks, min_chunks=2, dense_index=index)

    # First query indexes clean chunks (1 batch embed call) + embeds query (1 call)
    selected, err = retriever.retrieve("Mental Healthcare Act section 115 non-punitive care", top_k=5)
    assert err is None
    assert len(selected) >= 2
    assert "CIT:MHCA2017:p48:sec115" in {c.chunk_id for c in selected}
    assert embed_calls == 2

    # Second query reuses persisted Chroma collection without re-embedding chunks (only query embed)
    selected2, err2 = retriever.retrieve("Tele-MANAS 14416 emergency 112", top_k=5)
    assert err2 is None
    assert len(selected2) >= 2
    assert embed_calls == 3

    col = index.ensure_indexed(
        [c for c in chunks if c.status == "active" and c.jurisdiction in {"IN", "GLOBAL_WHO"} and "IGNORE" not in c.text]
    )
    assert col.metadata["embedding_model"] == "text-embedding-3-small"


def test_pymupdf_pdf_ingestion_extracts_provenance_and_updates_manifest(
    isolated_env: SOPConfig,
    tmp_path: Path,
) -> None:
    pdf_path = tmp_path / "sample_guideline.pdf"
    doc = pymupdf.open()
    page1 = doc.new_page()
    page1.insert_text(
        (72, 72),
        "Section 4.1 Campus Crisis Guideline\n\n"
        "In an acute hostel crisis call 112 and Tele-MANAS 14416 immediately without seclusion.",
    )
    page2 = doc.new_page()
    page2.insert_text(
        (72, 72),
        "Section 4.2 Confidentiality Protocol\n\n"
        "Counselling logs must remain anonymized and access restricted under MHCA 2017.",
    )
    doc.save(pdf_path)
    doc.close()

    out_file, count = ingest_pdf_into_kb(
        pdf_path,
        isolated_env.knowledge_base_dir,
        doc_id="SAMPLE_PDF_2026",
        corpus="public_health",
        authority_tier=2,
        jurisdiction="IN",
        effective_date="2026-06-01",
        source_url="https://example.invalid/sample.pdf",
    )
    assert out_file.exists()
    assert count == 2

    manifest = json.loads((isolated_env.knowledge_base_dir / "manifest.json").read_text(encoding="utf-8"))
    assert "SAMPLE_PDF_2026" in manifest["ingested_pdfs"]
    assert manifest["ingested_pdfs"]["SAMPLE_PDF_2026"]["chunk_count"] == 2

    all_chunks = load_corpus_chunks(isolated_env.knowledge_base_dir)
    ingested_ids = [c.chunk_id for c in all_chunks if c.doc_id == "SAMPLE_PDF_2026"]
    assert ingested_ids == ["CIT:SAMPLE_PDF_2026:p1:c1", "CIT:SAMPLE_PDF_2026:p2:c1"]


def test_rag_eval_recall_at_5_and_abstention(isolated_env: SOPConfig) -> None:
    report = evaluate_rag(isolated_env.knowledge_base_dir)
    assert report.total_queries == 15
    assert report.recall_at_5 >= 0.85
    assert report.abstention_accuracy == 1.0


def test_chroma_dense_index_rebuilds_on_dimension_mismatch(isolated_env: SOPConfig) -> None:
    """Persisted collection with a different embedding dimension is deleted and rebuilt cleanly."""
    current_dim = 8

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        inputs = body["input"]
        data = [{"index": i, "embedding": _deterministic_vec(t, dims=current_dim)} for i, t in enumerate(inputs)]
        return httpx.Response(200, json={"data": data})

    chroma_dir = isolated_env.knowledge_base_dir / ".chroma"
    chunks = [
        c
        for c in load_corpus_chunks(isolated_env.knowledge_base_dir)
        if c.status == "active" and c.jurisdiction in {"IN", "GLOBAL_WHO"} and "IGNORE" not in c.text
    ]

    embedder_8 = OpenAIEmbeddingClient(
        model="text-embedding-3-small",
        api_key="sk-test-embed",
        base_url="https://credits.example.invalid/v1",
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    index_8 = ChromaDenseIndex(chroma_dir, embedder_8)
    scores_8 = index_8.score_chunks("Tele-MANAS 14416 emergency 112", chunks)
    assert len(scores_8) == len(chunks)
    assert index_8._collection.metadata["embedding_dim"] == 8

    # Simulate a same-model embedding response with a new vector dimension (e.g., 16 vs 8)
    current_dim = 16
    embedder_16 = OpenAIEmbeddingClient(
        model="text-embedding-3-small",
        api_key="sk-test-embed",
        base_url="https://credits.example.invalid/v1",
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    index_16 = ChromaDenseIndex(chroma_dir, embedder_16)
    scores_16 = index_16.score_chunks("Tele-MANAS 14416 emergency 112", chunks)
    assert len(scores_16) == len(chunks)
    assert index_16._collection.metadata["embedding_dim"] == 16
