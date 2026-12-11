"""Local hybrid RAG, dense Chroma index, PyMuPDF ingestion, evaluation, and security controls."""

from .dense_index import ChromaDenseIndex, OpenAIEmbeddingClient
from .eval_rag import RAGEvalReport, evaluate_rag
from .ingest import ingest_pdf_into_kb, ingest_pdf_to_chunks
from .retriever import HybridRetriever, SourceConflictError, load_corpus_chunks, tokenize
from .sanitizer import INJECTION_PATTERN, is_suspicious_chunk, quarantine_chunks, wrap_untrusted_evidence

__all__ = [
    "ChromaDenseIndex",
    "INJECTION_PATTERN",
    "HybridRetriever",
    "OpenAIEmbeddingClient",
    "RAGEvalReport",
    "SourceConflictError",
    "evaluate_rag",
    "ingest_pdf_into_kb",
    "ingest_pdf_to_chunks",
    "is_suspicious_chunk",
    "load_corpus_chunks",
    "quarantine_chunks",
    "tokenize",
    "wrap_untrusted_evidence",
]
