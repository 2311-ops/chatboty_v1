"""Page-aware PDF text extraction using PyMuPDF.

Preserves real page numbers (never invents them), detects repeated
header/footer boilerplate, and flags pages with too little extractable text
to be a likely scanned/image page (OCR is not performed - see README).
"""

import logging
from collections import Counter
from dataclasses import dataclass

import fitz  # PyMuPDF

logger = logging.getLogger(__name__)

MIN_TEXT_CHARS_PER_PAGE = 40
REPEATED_LINE_MIN_PAGE_FRACTION = 0.4


@dataclass
class PdfPage:
    page_number: int  # 1-indexed, matches the real PDF page
    text: str
    lines: list[str]
    likely_scanned: bool = False


@dataclass
class ParsedPdf:
    source_path: str
    page_count: int
    pages: list[PdfPage]
    repeated_lines: set[str]
    scanned_page_numbers: list[int]
    title: str | None = None


def _clean_lines(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if line.strip()]


def detect_repeated_lines(pages: list[PdfPage]) -> set[str]:
    """Lines (e.g. running headers/footers) that appear on a large fraction
    of pages are boilerplate, not requirement content."""
    if not pages:
        return set()
    counter: Counter[str] = Counter()
    for page in pages:
        for line in set(page.lines):
            counter[line] += 1
    threshold = max(2, int(len(pages) * REPEATED_LINE_MIN_PAGE_FRACTION))
    return {line for line, count in counter.items() if count >= threshold}


def parse_pdf(path: str) -> ParsedPdf:
    with fitz.open(path) as doc:
        title = (doc.metadata or {}).get("title") or None
        pages: list[PdfPage] = []
        scanned: list[int] = []
        for index in range(doc.page_count):
            raw_text = doc[index].get_text()
            lines = _clean_lines(raw_text)
            likely_scanned = len(raw_text.strip()) < MIN_TEXT_CHARS_PER_PAGE
            if likely_scanned:
                scanned.append(index + 1)
            pages.append(PdfPage(page_number=index + 1, text=raw_text, lines=lines, likely_scanned=likely_scanned))

    repeated = detect_repeated_lines(pages)
    if scanned:
        logger.warning(
            "%s: %d page(s) have little extractable text and are likely scanned "
            "images; OCR fallback is not implemented, so these pages are treated "
            "as having no content: %s",
            path,
            len(scanned),
            scanned,
        )
    return ParsedPdf(
        source_path=path,
        page_count=len(pages),
        pages=pages,
        repeated_lines=repeated,
        scanned_page_numbers=scanned,
        title=title,
    )


def page_text_without_boilerplate(page: PdfPage, repeated_lines: set[str]) -> str:
    kept = [line for line in page.lines if line not in repeated_lines]
    return "\n".join(kept)
