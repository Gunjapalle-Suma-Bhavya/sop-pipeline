"""PyMuPDF PDF ingestion producing provenance-tagged EvidenceChunk JSON + manifest updates."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from sop_pipeline.models import EvidenceChunk
from sop_pipeline.utils import sha256_bytes, sha256_file, write_json_atomic

SECTION_HEADING_RE = re.compile(r"^\s*(?:Section|Sec\.?|Chapter|Clause)\s+[A-Za-z0-9.()-]+.*$", re.I)


def _split_paragraphs(page_text: str, max_chars: int = 1200) -> list[str]:
    """Split a PDF page into bounded paragraph chunks without cutting sentences mid-word."""
    raw_paras = [p.strip() for p in re.split(r"\n\s*\n", page_text) if p.strip()]
    chunks: list[str] = []
    buf = ""
    for para in raw_paras:
        if buf and len(buf) + len(para) + 1 > max_chars:
            chunks.append(buf.strip())
            buf = para
        else:
            buf = f"{buf}\n{para}".strip() if buf else para
    if buf:
        chunks.append(buf.strip())
    return chunks or ([page_text.strip()] if page_text.strip() else [])


def ingest_pdf_to_chunks(
    pdf_path: Path,
    *,
    doc_id: str,
    corpus: str,
    authority_tier: int,
    jurisdiction: str,
    effective_date: str,
    source_url: str,
    status: str = "active",
    max_chars_per_chunk: int = 1200,
) -> list[EvidenceChunk]:
    """Extract page- and section-level EvidenceChunk objects from a PDF via PyMuPDF."""
    import pymupdf

    extracted: list[EvidenceChunk] = []
    with pymupdf.open(pdf_path) as doc:
        for page_idx, page in enumerate(doc, start=1):
            text = page.get_text("text") or ""
            if not text.strip():
                continue

            current_section = f"p.{page_idx}"
            for line in text.splitlines():
                if SECTION_HEADING_RE.match(line):
                    current_section = line.strip()[:80]
                    break

            for part_idx, chunk_text in enumerate(_split_paragraphs(text, max_chars=max_chars_per_chunk), start=1):
                digest = sha256_bytes(chunk_text.encode("utf-8"))
                chunk_id = f"CIT:{doc_id}:p{page_idx}:c{part_idx}"
                extracted.append(
                    EvidenceChunk(
                        chunk_id=chunk_id,
                        doc_id=doc_id,
                        corpus=corpus,
                        authority_tier=authority_tier,
                        jurisdiction=jurisdiction,
                        effective_date=effective_date,
                        status=status,
                        page_number=page_idx,
                        section_ref=current_section,
                        source_url=source_url,
                        sha256=digest,
                        text=chunk_text,
                    )
                )
    return extracted


def ingest_pdf_into_kb(
    pdf_path: Path,
    knowledge_base_dir: Path,
    *,
    doc_id: str,
    corpus: str,
    authority_tier: int,
    jurisdiction: str,
    effective_date: str,
    source_url: str,
    status: str = "active",
) -> tuple[Path, int]:
    """Ingest a PDF into knowledge_base/<corpus>/ingested_<doc_id>.json and update manifest.json."""
    chunks = ingest_pdf_to_chunks(
        pdf_path,
        doc_id=doc_id,
        corpus=corpus,
        authority_tier=authority_tier,
        jurisdiction=jurisdiction,
        effective_date=effective_date,
        source_url=source_url,
        status=status,
    )
    out_file = knowledge_base_dir / corpus / f"ingested_{doc_id.lower()}.json"
    write_json_atomic(out_file, [c.model_dump(mode="json") for c in chunks])

    manifest_path = knowledge_base_dir / "manifest.json"
    manifest: dict[str, Any] = (
        json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest_path.exists()
        else {"manifest_version": "1.0.0", "corpora": {}, "negative_fixtures": []}
    )
    manifest.setdefault("ingested_pdfs", {})[doc_id] = {
        "file": f"{corpus}/{out_file.name}",
        "chunk_count": len(chunks),
        "sha256": sha256_file(out_file),
        "source_pdf": pdf_path.name,
        "jurisdiction": jurisdiction,
        "status": status,
    }
    write_json_atomic(manifest_path, manifest)
    return out_file, len(chunks)
