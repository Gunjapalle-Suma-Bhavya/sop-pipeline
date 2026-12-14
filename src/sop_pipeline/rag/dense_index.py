"""Persistent local ChromaDB dense vector index backed by OpenAI-compatible /v1/embeddings."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import httpx

from sop_pipeline.models import EvidenceChunk
from sop_pipeline.utils import sha256_json


class OpenAIEmbeddingClient:
    """Calls OpenAI-compatible POST /embeddings for dense chunk and query vectors."""

    def __init__(
        self,
        *,
        model: str | None = None,
        api_key: str | None = None,
        base_url: str | None = None,
        timeout: float = 30.0,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.model = (
            model
            or os.getenv("SOP_EMBEDDING_MODEL")
            or os.getenv("OPENAI_EMBEDDING_MODEL")
            or "text-embedding-3-small"
        )
        self.api_key = api_key or os.getenv("OPENAI_API_KEY") or os.getenv("SOP_API_KEY") or ""
        raw_base = (
            base_url
            or os.getenv("OPENAI_EMBEDDING_BASE_URL")
            or os.getenv("OPENAI_BASE_URL")
            or os.getenv("SOP_BASE_URL")
            or "https://api.openai.com/v1"
        )
        self.base_url = raw_base.rstrip("/")
        self.timeout = timeout
        self._client = http_client
        self.embedding_calls = 0
        self.embedding_tokens = 0

        if not self.api_key:
            raise ValueError("Missing OPENAI_API_KEY (or SOP_API_KEY) for OpenAIEmbeddingClient.")

    def embed(self, texts: list[str]) -> list[list[float]]:
        """Embed a batch of strings into float vectors."""
        if not texts:
            return []
        url = f"{self.base_url}/embeddings"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload = {"model": self.model, "input": texts}
        client = self._client or httpx.Client(timeout=self.timeout)
        owns = self._client is None
        try:
            resp = client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()
            self.embedding_calls += 1
            usage = data.get("usage")
            if isinstance(usage, dict):
                self.embedding_tokens += int(usage.get("total_tokens") or usage.get("prompt_tokens") or 0)
            items = sorted(data["data"], key=lambda item: item["index"])
            return [list(map(float, item["embedding"])) for item in items]
        finally:
            if owns:
                client.close()


class ChromaDenseIndex:
    """Persistent local ChromaDB collection recording embedding_model and corpus_hash."""

    def __init__(
        self,
        persist_dir: Path,
        embedder: OpenAIEmbeddingClient,
        *,
        collection_prefix: str = "sop_chunks",
    ) -> None:
        import chromadb

        self.persist_dir = Path(persist_dir)
        self.persist_dir.mkdir(parents=True, exist_ok=True)
        self.embedder = embedder
        self.client = chromadb.PersistentClient(path=str(self.persist_dir))
        safe_model = "".join(ch if ch.isalnum() else "_" for ch in embedder.model).strip("_")
        self.collection_name = f"{collection_prefix}_{safe_model}"[:63]
        self._collection: Any = None

    def ensure_indexed(
        self,
        chunks: list[EvidenceChunk],
        *,
        expected_dim: int | None = None,
        force_rebuild: bool = False,
    ) -> Any:
        """Create or reuse persistent ChromaDB collection synced to chunks + embedding_model + embedding_dim."""
        corpus_sig = sha256_json(
            {
                "embedding_model": self.embedder.model,
                "chunks": [(c.chunk_id, c.sha256) for c in chunks],
            }
        )
        collection = self.client.get_or_create_collection(
            name=self.collection_name,
            metadata={
                "hnsw:space": "cosine",
                "embedding_model": self.embedder.model,
                "corpus_sig": corpus_sig,
            },
        )
        existing_meta = collection.metadata or {}
        existing_dim = existing_meta.get("embedding_dim")
        dim_matches = expected_dim is None or (existing_dim is not None and int(existing_dim) == expected_dim)
        if (
            not force_rebuild
            and existing_meta.get("corpus_sig") == corpus_sig
            and collection.count() == len(chunks)
            and dim_matches
        ):
            self._collection = collection
            return collection

        # Rebuild collection when corpus, embedding_model, or embedding dimension changed
        self.client.delete_collection(name=self.collection_name)

        embeddings = self.embedder.embed([c.text for c in chunks]) if chunks else []
        embedding_dim = len(embeddings[0]) if embeddings else (expected_dim or 0)
        collection = self.client.get_or_create_collection(
            name=self.collection_name,
            metadata={
                "hnsw:space": "cosine",
                "embedding_model": self.embedder.model,
                "corpus_sig": corpus_sig,
                "embedding_dim": embedding_dim,
            },
        )

        if chunks:
            collection.upsert(
                ids=[c.chunk_id for c in chunks],
                embeddings=embeddings,
                documents=[c.text for c in chunks],
                metadatas=[
                    {
                        "doc_id": c.doc_id,
                        "corpus": c.corpus,
                        "authority_tier": c.authority_tier,
                        "jurisdiction": c.jurisdiction,
                        "status": c.status,
                        "page_number": c.page_number,
                        "section_ref": c.section_ref,
                        "sha256": c.sha256,
                        "embedding_model": self.embedder.model,
                        "embedding_dim": embedding_dim,
                    }
                    for c in chunks
                ],
            )
        self._collection = collection
        return collection

    def score_chunks(self, query: str, clean_chunks: list[EvidenceChunk]) -> list[float]:
        """Return cosine similarity scores aligned with clean_chunks."""
        if not clean_chunks:
            return []
        collection = self.ensure_indexed(clean_chunks)
        q_vec = self.embedder.embed([query])[0]
        existing_dim = (collection.metadata or {}).get("embedding_dim")
        if existing_dim is not None and int(existing_dim) != len(q_vec):
            collection = self.ensure_indexed(
                clean_chunks,
                expected_dim=len(q_vec),
                force_rebuild=True,
            )
        try:
            result = collection.query(
                query_embeddings=[q_vec],
                n_results=len(clean_chunks),
                include=["distances"],
            )
        except Exception as exc:
            if "dimension" not in str(exc).lower():
                raise
            collection = self.ensure_indexed(
                clean_chunks,
                expected_dim=len(q_vec),
                force_rebuild=True,
            )
            result = collection.query(
                query_embeddings=[q_vec],
                n_results=len(clean_chunks),
                include=["distances"],
            )
        ids = result.get("ids", [[]])[0]
        distances = result.get("distances", [[]])[0]
        sim_by_id = {cid: max(0.0, 1.0 - float(dist)) for cid, dist in zip(ids, distances)}
        return [sim_by_id.get(c.chunk_id, 0.0) for c in clean_chunks]
