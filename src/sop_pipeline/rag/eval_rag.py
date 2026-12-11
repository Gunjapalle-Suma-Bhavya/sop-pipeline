"""RAG recall@5 evaluation and relevance threshold calibration benchmark."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sop_pipeline.rag.retriever import HybridRetriever, load_corpus_chunks


@dataclass
class RAGEvalReport:
    """Summary metrics over labelled evaluation queries."""

    total_queries: int
    positive_queries: int
    negative_queries: int
    recall_at_5: float
    mrr_at_5: float
    abstention_accuracy: float
    per_query: list[dict[str, Any]]


def evaluate_rag(
    knowledge_base_dir: Path,
    eval_queries_path: Path | None = None,
    *,
    min_chunks: int = 2,
    min_overlap_tokens: int = 1,
    dense_index: Any = None,
) -> RAGEvalReport:
    """Run ~15 labelled evaluation queries and compute recall@5, MRR@5, and abstention accuracy."""
    q_path = eval_queries_path or (knowledge_base_dir / "eval_queries.json")
    queries = json.loads(q_path.read_text(encoding="utf-8"))
    chunks = load_corpus_chunks(knowledge_base_dir)
    retriever = HybridRetriever(
        chunks,
        min_chunks=min_chunks,
        min_overlap_tokens=min_overlap_tokens,
        dense_index=dense_index,
    )

    pos_recalls: list[float] = []
    pos_mrrs: list[float] = []
    neg_correct = 0
    neg_total = 0
    details: list[dict[str, Any]] = []

    for item in queries:
        selected, err = retriever.retrieve(
            item["query"],
            chapter_id=item.get("chapter_id"),
            top_k=5,
        )
        got_ids = [c.chunk_id for c in selected]
        expected = set(item.get("expected_chunk_ids", []))
        if item.get("expect_abstain"):
            neg_total += 1
            ok = err == "INSUFFICIENT_EVIDENCE" and not got_ids
            if ok:
                neg_correct += 1
            details.append({"id": item["id"], "type": "negative", "abstained": ok, "error": err})
        else:
            hits = len(expected & set(got_ids))
            recall = hits / len(expected) if expected else 1.0
            rr = 0.0
            for rank, cid in enumerate(got_ids, start=1):
                if cid in expected:
                    rr = 1.0 / rank
                    break
            pos_recalls.append(recall)
            pos_mrrs.append(rr)
            details.append(
                {
                    "id": item["id"],
                    "type": "positive",
                    "recall_at_5": round(recall, 3),
                    "rr": round(rr, 3),
                    "retrieved": got_ids,
                }
            )

    return RAGEvalReport(
        total_queries=len(queries),
        positive_queries=len(pos_recalls),
        negative_queries=neg_total,
        recall_at_5=round(sum(pos_recalls) / len(pos_recalls), 4) if pos_recalls else 0.0,
        mrr_at_5=round(sum(pos_mrrs) / len(pos_mrrs), 4) if pos_mrrs else 0.0,
        abstention_accuracy=round(neg_correct / neg_total, 4) if neg_total else 1.0,
        per_query=details,
    )


if __name__ == "__main__":
    kb = Path(__file__).resolve().parents[3] / "knowledge_base"
    report = evaluate_rag(kb)
    print(
        json.dumps(
            {
                "total_queries": report.total_queries,
                "recall_at_5": report.recall_at_5,
                "mrr_at_5": report.mrr_at_5,
                "abstention_accuracy": report.abstention_accuracy,
            },
            indent=2,
        )
    )
