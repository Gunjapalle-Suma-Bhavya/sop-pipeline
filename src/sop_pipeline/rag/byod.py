"""Runtime Bring-Your-Own-Document (BYOD) ingestion, validation, and PII pre-scanner."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import yaml

from sop_pipeline.models import EvidenceChunk
from sop_pipeline.utils import EventLogger, sha256_bytes, sha256_file
from .ingest import _split_paragraphs, ingest_pdf_to_chunks

ALLOWED_BYOD_EXTENSIONS = {".pdf", ".md", ".txt", ".yaml", ".yml", ".json"}
MAX_BYOD_FILE_BYTES = 10 * 1024 * 1024  # 10 MB per file

EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
SYNTHETIC_EMAIL_DOMAINS = (
    "@example.invalid",
    "@example.com",
    "@example.org",
    "@synthetic.local",
    "@test.local",
)
MOBILE_IN_RE = re.compile(r"(?<!\d)(?:\+91[-\s]?)?[6-9]\d{9}(?!\d)")
AADHAAR_RE = re.compile(r"\b[2-9]\d{3}[-\s]?\d{4}[-\s]?\d{4}\b")
STUDENT_ID_LABEL_RE = re.compile(
    r"\b(?:student\s+name|roll\s*(?:no|number)|reg(?:istration)?\s*(?:no|number))\s*[:=]\s*([^\r\n,;]{2,40})",
    re.IGNORECASE,
)
SAFE_LABEL_TOKENS = ("synthetic", "example", "anonym", "redacted", "role", "n/a", "none", "placeholder")
MD_HEADING_RE = re.compile(r"^\s{0,3}(#{1,4})\s+(.+?)\s*$")


class BYODValidationError(ValueError):
    """Raised when uploaded college documents fail format, size, or parsing checks."""


class PIIViolationError(BYODValidationError):
    """Raised when accidental student/personal PII is detected in uploaded college documents."""

    def __init__(self, findings: list[str]) -> None:
        self.findings = findings
        summary = "; ".join(findings[:5])
        super().__init__(f"PII_DETECTED: {summary}")


def _sanitize_doc_stem(filename: str) -> str:
    stem = Path(filename).stem.upper()
    cleaned = re.sub(r"[^A-Z0-9]+", "_", stem).strip("_")
    return (cleaned or "DOC")[:24]


def scan_text_for_pii(text: str, *, source_name: str) -> list[str]:
    """Deterministically detect personal student emails, mobile numbers, Aadhaar IDs, or roll labels."""
    findings: list[str] = []

    for match in EMAIL_RE.finditer(text):
        email = match.group(0).lower()
        if not any(email.endswith(dom) for dom in SYNTHETIC_EMAIL_DOMAINS):
            findings.append(f"{source_name}: personal email address detected ({email})")

    for match in MOBILE_IN_RE.finditer(text):
        digits = re.sub(r"\D", "", match.group(0))
        if digits.startswith("91") and len(digits) == 12:
            digits = digits[2:]
        # Allow obviously synthetic 555 / 000 patterns
        if "000555" in digits or digits.startswith("000"):
            continue
        findings.append(f"{source_name}: personal mobile number detected")

    for match in AADHAAR_RE.finditer(text):
        findings.append(f"{source_name}: 12-digit national ID pattern detected")

    for match in STUDENT_ID_LABEL_RE.finditer(text):
        val = match.group(1).strip().lower()
        if not any(tok in val for tok in SAFE_LABEL_TOKENS):
            findings.append(f"{source_name}: explicit student name/roll number label detected")

    return list(dict.fromkeys(findings))


def _parse_markdown_or_text(
    path: Path,
    *,
    doc_id: str,
    file_sha: str,
) -> list[EvidenceChunk]:
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    blocks: list[tuple[int, str, str]] = []
    current_heading = path.name
    current_start = 1
    buf: list[str] = []

    for line_no, line in enumerate(lines, start=1):
        heading_match = MD_HEADING_RE.match(line)
        if heading_match:
            if buf:
                blocks.append((current_start, current_heading, "\n".join(buf).strip()))
                buf = []
            current_heading = heading_match.group(2).strip()[:80]
            current_start = line_no
        else:
            buf.append(line)
    if buf:
        blocks.append((current_start, current_heading, "\n".join(buf).strip()))

    chunks: list[EvidenceChunk] = []
    part_idx = 0
    for start_line, heading, block_text in blocks:
        if not block_text:
            continue
        for sub_text in _split_paragraphs(block_text, max_chars=1200):
            part_idx += 1
            chunks.append(
                EvidenceChunk(
                    chunk_id=f"CIT:{doc_id}:L{start_line}:c{part_idx}",
                    doc_id=doc_id,
                    corpus="institutional_ops",
                    authority_tier=3,
                    jurisdiction="IN",
                    effective_date="2026-01-01",
                    status="active",
                    page_number=start_line,
                    section_ref=heading,
                    source_url=f"byod://{path.name}",
                    sha256=sha256_bytes(sub_text.encode("utf-8")) if sub_text else file_sha,
                    text=sub_text,
                )
            )
    return chunks


def _flatten_structured_obj(obj: Any, prefix: str = "") -> list[tuple[str, str]]:
    """Convert YAML/JSON mapping/list into readable (key_path, text) blocks."""
    if isinstance(obj, dict):
        items: list[tuple[str, str]] = []
        for k, v in obj.items():
            key_path = f"{prefix}.{k}" if prefix else str(k)
            if isinstance(v, (dict, list)):
                rendered = json.dumps({str(k): v}, ensure_ascii=False, indent=2)
                if len(rendered) <= 1200:
                    items.append((key_path, f"{key_path}: {json.dumps(v, ensure_ascii=False)}"))
                else:
                    items.extend(_flatten_structured_obj(v, key_path))
            else:
                items.append((key_path, f"{key_path}: {v}"))
        return items
    if isinstance(obj, list):
        items = []
        for idx, elem in enumerate(obj):
            key_path = f"{prefix}[{idx}]"
            if isinstance(elem, (dict, list)):
                items.append((key_path, f"{key_path}: {json.dumps(elem, ensure_ascii=False)}"))
            else:
                items.append((key_path, f"{key_path}: {elem}"))
        return items
    return [(prefix or "root", str(obj))]


def _parse_yaml_or_json(
    path: Path,
    *,
    doc_id: str,
) -> list[EvidenceChunk]:
    raw_text = path.read_text(encoding="utf-8")
    try:
        if path.suffix.lower() in {".yaml", ".yml"}:
            parsed = yaml.safe_load(raw_text)
        else:
            parsed = json.loads(raw_text)
    except Exception as exc:
        raise BYODValidationError(f"Failed to parse {path.name}: {exc}") from exc

    if parsed is None:
        return []

    pairs = _flatten_structured_obj(parsed)
    # Group small scalar pairs up to ~900 chars per chunk so retrieval has coherent context
    grouped: list[tuple[str, str]] = []
    cur_keys: list[str] = []
    cur_lines: list[str] = []
    cur_len = 0
    for key_path, line in pairs:
        if cur_lines and cur_len + len(line) + 1 > 900:
            grouped.append((cur_keys[0], "\n".join(cur_lines)))
            cur_keys = []
            cur_lines = []
            cur_len = 0
        cur_keys.append(key_path)
        cur_lines.append(line)
        cur_len += len(line) + 1
    if cur_lines:
        grouped.append((cur_keys[0], "\n".join(cur_lines)))

    chunks: list[EvidenceChunk] = []
    for idx, (sec_key, text) in enumerate(grouped, start=1):
        chunks.append(
            EvidenceChunk(
                chunk_id=f"CIT:{doc_id}:k{idx}",
                doc_id=doc_id,
                corpus="institutional_ops",
                authority_tier=3,
                jurisdiction="IN",
                effective_date="2026-01-01",
                status="active",
                page_number=idx,
                section_ref=sec_key[:80],
                source_url=f"byod://{path.name}",
                sha256=sha256_bytes(text.encode("utf-8")),
                text=text,
            )
        )
    return chunks


def ingest_college_docs_dir(
    college_docs_dir: Path,
    *,
    logger: EventLogger | None = None,
) -> tuple[list[EvidenceChunk], dict[str, str]]:
    """
    Validate, PII-scan, and parse user-supplied college documents into EvidenceChunks.

    Returns (chunks, file_sha256_map).
    """
    docs_dir = Path(college_docs_dir)
    if not docs_dir.exists() or not docs_dir.is_dir():
        raise BYODValidationError(f"College documents directory not found: {docs_dir}")

    files = sorted(p for p in docs_dir.iterdir() if p.is_file() and not p.name.startswith("."))
    if not files:
        raise BYODValidationError(f"No supported college documents found in {docs_dir}")

    all_chunks: list[EvidenceChunk] = []
    file_hashes: dict[str, str] = {}
    pii_findings: list[str] = []

    for fpath in files:
        ext = fpath.suffix.lower()
        if ext not in ALLOWED_BYOD_EXTENSIONS:
            raise BYODValidationError(
                f"Unsupported file type '{ext}' for {fpath.name}. Allowed: {sorted(ALLOWED_BYOD_EXTENSIONS)}"
            )
        size = fpath.stat().st_size
        if size > MAX_BYOD_FILE_BYTES:
            raise BYODValidationError(f"File {fpath.name} exceeds 10 MB limit ({size} bytes).")

        file_sha = sha256_file(fpath)
        file_hashes[fpath.name] = file_sha
        doc_id = f"BYOD_{_sanitize_doc_stem(fpath.name)}"

        if ext == ".pdf":
            try:
                chunks = ingest_pdf_to_chunks(
                    fpath,
                    doc_id=doc_id,
                    corpus="institutional_ops",
                    authority_tier=3,
                    jurisdiction="IN",
                    effective_date="2026-01-01",
                    source_url=f"byod://{fpath.name}",
                    status="active",
                )
            except Exception as exc:
                raise BYODValidationError(f"Failed to read PDF {fpath.name}: {exc}") from exc
        elif ext in {".md", ".txt"}:
            chunks = _parse_markdown_or_text(fpath, doc_id=doc_id, file_sha=file_sha)
        else:
            chunks = _parse_yaml_or_json(fpath, doc_id=doc_id)

        for chunk in chunks:
            pii_findings.extend(scan_text_for_pii(chunk.text, source_name=fpath.name))

        all_chunks.extend(chunks)

    if pii_findings:
        unique_pii = list(dict.fromkeys(pii_findings))
        if logger is not None:
            logger.log("PII_SCAN_FAILED", findings=unique_pii)
        raise PIIViolationError(unique_pii)

    if logger is not None:
        logger.log("PII_SCAN_PASSED", file_count=len(files))
        logger.log("BYOD_DOCS_INGESTED", file_count=len(files), chunk_count=len(all_chunks))

    return all_chunks, file_hashes
