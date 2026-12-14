"""Local hybrid RAG, dense Chroma index, PyMuPDF ingestion, evaluation, and security controls."""

from __future__ import annotations

from typing import Any

from .byod import (
    ALLOWED_BYOD_EXTENSIONS,
    BYODValidationError,
    PIIViolationError,
    ingest_college_docs_dir,
    scan_text_for_pii,
)
from .dense_index import ChromaDenseIndex, OpenAIEmbeddingClient
from .ingest import ingest_pdf_into_kb, ingest_pdf_to_chunks
from .retriever import HybridRetriever, SourceConflictError, load_corpus_chunks, tokenize
from .sanitizer import INJECTION_PATTERN, is_suspicious_chunk, quarantine_chunks, wrap_untrusted_evidence

__all__ = [
    "ALLOWED_BYOD_EXTENSIONS",
    "BYODValidationError",
    "ChromaDenseIndex",
    "INJECTION_PATTERN",
    "HybridRetriever",
    "OpenAIEmbeddingClient",
    "PIIViolationError",
    "RAGEvalReport",
    "SourceConflictError",
    "evaluate_rag",
    "ingest_college_docs_dir",
    "ingest_pdf_into_kb",
    "ingest_pdf_to_chunks",
    "is_suspicious_chunk",
    "load_corpus_chunks",
    "quarantine_chunks",
    "scan_text_for_pii",
    "tokenize",
    "wrap_untrusted_evidence",
]


def __getattr__(name: str) -> Any:
    """Lazy-load eval_rag so `python -m sop_pipeline.rag.eval_rag` triggers no RuntimeWarning."""
    if name in {"RAGEvalReport", "evaluate_rag"}:
        from . import eval_rag

        return getattr(eval_rag, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
