"""Local hybrid RAG retriever (BM25 + dense/TF-IDF cosine + RRF + evidence gate)."""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter
from pathlib import Path
from typing import Any

from rank_bm25 import BM25Okapi

from sop_pipeline.models import EvidenceChunk
from sop_pipeline.utils import EventLogger
from .sanitizer import quarantine_chunks

TOKEN_RE = re.compile(r"\w+")
ALLOWED_STATUSES = {"active", "current"}
ALLOWED_JURISDICTIONS = {"IN", "GLOBAL_WHO"}


class SourceConflictError(RuntimeError):
    """Raised when active same-tier sources directly contradict each other."""


def tokenize(text: str) -> list[str]:
    return TOKEN_RE.findall(text.lower())


def _hash_tf_vector(text: str, dims: int = 128) -> list[float]:
    """Deterministic offline dense projection for mock/fallback cosine similarity."""
    vec = [0.0] * dims
    counts = Counter(tokenize(text))
    for tok, freq in counts.items():
        digest = hashlib.sha256(tok.encode("utf-8")).digest()
        idx = int.from_bytes(digest[:2], "big") % dims
        sign = 1.0 if (digest[2] % 2 == 0) else -1.0
        vec[idx] += sign * (1.0 + math.log1p(freq))
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def _cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))


def load_corpus_chunks(knowledge_base_dir: Path) -> list[EvidenceChunk]:
    """Load all chunks from the four versioned JSON corpora under knowledge_base/."""
    chunks: list[EvidenceChunk] = []
    skip_names = {"manifest.json", "eval_queries.json"}
    for json_file in sorted(knowledge_base_dir.rglob("*.json")):
        if json_file.name in skip_names or ".chroma" in json_file.parts:
            continue
        raw = json.loads(json_file.read_text(encoding="utf-8"))
        if isinstance(raw, list):
            for item in raw:
                chunks.append(EvidenceChunk.model_validate(item))
    return chunks


def _detect_same_tier_conflict(chunks: list[EvidenceChunk]) -> str | None:
    """Detect conflicting directives among active same-tier sources."""
    by_tier: dict[int, list[EvidenceChunk]] = {}
    for c in chunks:
        by_tier.setdefault(c.authority_tier, []).append(c)

    for tier, group in by_tier.items():
        if len(group) < 2:
            continue
        texts = [c.text.lower() for c in group]
        has_immediate = any("call 112 immediately" in t or "0-minute response" in t for t in texts)
        has_delay = any("wait 24 hours" in t or "wait 24h" in t or "do not call 112" in t for t in texts)
        if has_immediate and has_delay:
            return f"SOURCE_CONFLICT: Tier {tier} sources contain contradictory 112 timing directives."
        has_non_punitive = any("shall not be tried or punished" in t or "non-punitive" in t for t in texts)
        has_punitive = any("must punish" in t or "criminalize suicide attempt" in t for t in texts)
        if has_non_punitive and has_punitive:
            return f"SOURCE_CONFLICT: Tier {tier} sources contain contradictory legal framing."
    return None


class HybridRetriever:
    """Hybrid BM25 + dense vector retriever fused with Reciprocal Rank Fusion (k=60)."""

    def __init__(
        self,
        chunks: list[EvidenceChunk],
        *,
        rrf_k: int = 60,
        min_chunks: int = 2,
        min_overlap_tokens: int = 1,
        min_relevance_score: float = 0.01,
        logger: EventLogger | None = None,
        dense_index: Any = None,
    ) -> None:
        self.all_chunks = chunks
        self.rrf_k = rrf_k
        self.min_chunks = min_chunks
        self.min_overlap_tokens = min_overlap_tokens
        self.min_relevance_score = min_relevance_score
        self.logger = logger
        self.dense_index = dense_index

    def retrieve(
        self,
        query: str,
        *,
        chapter_id: str | None = None,
        top_k: int = 5,
    ) -> tuple[list[EvidenceChunk], str | None]:
        """
        Execute metadata pre-filter, injection quarantine, hybrid RRF, and evidence gate.

        Returns (selected_chunks, error_code_or_none).
        """
        # 1. Strict metadata pre-filter
        filtered = [
            c
            for c in self.all_chunks
            if c.status.lower() in ALLOWED_STATUSES and c.jurisdiction in ALLOWED_JURISDICTIONS
        ]

        # 2. Prompt-injection quarantine
        clean, _ = quarantine_chunks(filtered, logger=self.logger, chapter_id=chapter_id)
        if not clean:
            return [], "INSUFFICIENT_EVIDENCE"

        q_tokens = tokenize(query)
        q_set = set(q_tokens)
        if not q_tokens:
            return [], "INSUFFICIENT_EVIDENCE"

        # 3. Lexical BM25 ranking
        tokenized_docs = [tokenize(c.text) for c in clean]
        bm25 = BM25Okapi(tokenized_docs)
        bm25_scores = bm25.get_scores(q_tokens)
        bm25_ranked = sorted(
            range(len(clean)),
            key=lambda i: (-float(bm25_scores[i]), clean[i].authority_tier, clean[i].chunk_id),
        )

        # 4. Dense cosine ranking (ChromaDB + /v1/embeddings when configured, else offline hash-TF fallback)
        dense_scores: list[float] | None = None
        if self.dense_index is not None:
            try:
                dense_scores = self.dense_index.score_chunks(query, clean)
            except Exception as exc:
                if self.logger is not None:
                    self.logger.log("DENSE_INDEX_FALLBACK", reason=str(exc))
                dense_scores = None
        if dense_scores is None:
            q_vec = _hash_tf_vector(query)
            dense_scores = [_cosine(q_vec, _hash_tf_vector(c.text)) for c in clean]
        dense_ranked = sorted(
            range(len(clean)),
            key=lambda i: (-dense_scores[i], clean[i].authority_tier, clean[i].chunk_id),
        )

        # 5. Reciprocal Rank Fusion (k=60), top-8 narrowed to top-k (5)
        rrf_scores: dict[int, float] = {i: 0.0 for i in range(len(clean))}
        for rank, idx in enumerate(bm25_ranked, start=1):
            rrf_scores[idx] += 1.0 / (self.rrf_k + rank)
        for rank, idx in enumerate(dense_ranked, start=1):
            rrf_scores[idx] += 1.0 / (self.rrf_k + rank)

        top8_indices = sorted(
            range(len(clean)),
            key=lambda i: (-rrf_scores[i], clean[i].authority_tier, clean[i].chunk_id),
        )[:8]

        # Relevance filter: require lexical overlap, positive BM25/dense signal, and minimum RRF relevance
        qualified: list[EvidenceChunk] = []
        for idx in top8_indices:
            chunk = clean[idx]
            overlap = len(q_set & set(tokenized_docs[idx]))
            if (
                overlap >= self.min_overlap_tokens
                and (bm25_scores[idx] > 0 or dense_scores[idx] > 0.12)
                and rrf_scores[idx] >= self.min_relevance_score
            ):
                qualified.append(chunk.model_copy(update={"score": round(rrf_scores[idx], 6)}))

        selected = qualified[:top_k]

        # 6. Evidence abstention gate
        if len(selected) < self.min_chunks:
            if self.logger is not None:
                self.logger.log("INSUFFICIENT_EVIDENCE", chapter_id=chapter_id, count=len(selected))
            return [], "INSUFFICIENT_EVIDENCE"

        # 7. Same-tier conflict check
        conflict = _detect_same_tier_conflict(selected)
        if conflict is not None:
            if self.logger is not None:
                self.logger.log("SOURCE_CONFLICT", chapter_id=chapter_id, detail=conflict)
            return [], "SOURCE_CONFLICT"

        return selected, None
