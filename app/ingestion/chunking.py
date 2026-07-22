"""Section-aware chunking of parsed PDF manuals into indexable knowledge chunks.

Heading detection is a text-pattern heuristic (numbered headings, short
ALL-CAPS lines) rather than font-metadata analysis, which keeps this simple
and dependency-free at the cost of missing some visually-styled headings -
documented as a known limitation in the README.
"""

import hashlib
import re
from dataclasses import dataclass
from datetime import UTC, datetime

from app.agent.schemas import TrustNamespace
from app.ingestion.pdf_parser import ParsedPdf, page_text_without_boilerplate

_NUMBERED_HEADING_RE = re.compile(r"^\d+(\.\d+){0,3}\.?\s+\S")
_ALLCAPS_HEADING_RE = re.compile(r"^[A-Z][A-Z0-9 \-/&,]{3,79}$")

_TARGET_CHUNK_CHARS = 1000
_MAX_CHUNK_CHARS = 1600


@dataclass
class RawChunk:
    source_file: str
    page_number: int
    section_heading: str | None
    subsection_heading: str | None
    chunk_text: str


def _is_heading(line: str) -> tuple[bool, int]:
    """Returns (is_heading, level) - level 1 for top-level numbered/ALLCAPS
    headings, level 2 for a numbered sub-heading (e.g. '2.3.1')."""
    if _NUMBERED_HEADING_RE.match(line):
        depth = line.split(" ", 1)[0].rstrip(".").count(".") + 1
        return True, (1 if depth <= 1 else 2)
    if _ALLCAPS_HEADING_RE.match(line) and len(line.split()) <= 12:
        return True, 1
    return False, 0


def chunk_parsed_pdf(parsed: ParsedPdf, source_file: str) -> list[RawChunk]:
    chunks: list[RawChunk] = []
    section_heading: str | None = None
    subsection_heading: str | None = None
    buffer: list[str] = []
    buffer_start_page: int | None = None

    def flush():
        nonlocal buffer, buffer_start_page
        text = "\n".join(buffer).strip()
        if text:
            chunks.append(
                RawChunk(
                    source_file=source_file,
                    page_number=buffer_start_page or 1,
                    section_heading=section_heading,
                    subsection_heading=subsection_heading,
                    chunk_text=text,
                )
            )
        buffer = []
        buffer_start_page = None

    for page in parsed.pages:
        if page.likely_scanned:
            continue
        text = page_text_without_boilerplate(page, parsed.repeated_lines)
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            is_heading, level = _is_heading(line)
            if is_heading:
                flush()
                if level == 1:
                    section_heading = line
                    subsection_heading = None
                else:
                    subsection_heading = line
                continue
            if buffer_start_page is None:
                buffer_start_page = page.page_number
            buffer.append(line)
            current_len = sum(len(b) for b in buffer)
            if current_len >= _TARGET_CHUNK_CHARS:
                flush()
    flush()

    # Defensive split for any oversized chunk (e.g. a very dense page with no headings).
    final: list[RawChunk] = []
    for chunk in chunks:
        if len(chunk.chunk_text) <= _MAX_CHUNK_CHARS:
            final.append(chunk)
            continue
        text = chunk.chunk_text
        for start in range(0, len(text), _MAX_CHUNK_CHARS):
            final.append(
                RawChunk(
                    source_file=chunk.source_file,
                    page_number=chunk.page_number,
                    section_heading=chunk.section_heading,
                    subsection_heading=chunk.subsection_heading,
                    chunk_text=text[start : start + _MAX_CHUNK_CHARS],
                )
            )
    return final


def build_chunk_records(
    raw_chunks: list[RawChunk],
    *,
    source_title: str | None,
    source_version: str | None,
    source_date: str | None,
    document_hash: str,
    trust_namespace: TrustNamespace = TrustNamespace.TRUSTED_PRODUCT_KNOWLEDGE,
) -> list[dict]:
    now = datetime.now(UTC).isoformat()
    records = []
    for i, chunk in enumerate(raw_chunks):
        chunk_hash = hashlib.sha256(
            f"{chunk.source_file}:{chunk.page_number}:{i}:{chunk.chunk_text}".encode()
        ).hexdigest()
        records.append(
            {
                "chunk_id": f"{document_hash[:12]}-{i:05d}",
                "source_file": chunk.source_file,
                "source_title": source_title,
                "source_version": source_version,
                "source_date": source_date,
                "page_number": chunk.page_number,
                "printed_page_label": str(chunk.page_number),
                "section_heading": chunk.section_heading,
                "subsection_heading": chunk.subsection_heading,
                "chunk_text": chunk.chunk_text,
                "chunk_hash": chunk_hash,
                "document_hash": document_hash,
                "trust_namespace": trust_namespace.value,
                "ingestion_timestamp": now,
            }
        )
    return records
