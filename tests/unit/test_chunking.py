"""Unit tests for section-aware chunking of parsed manual PDFs."""

from app.ingestion.chunking import build_chunk_records, chunk_parsed_pdf
from app.ingestion.pdf_parser import ParsedPdf, PdfPage


def _page(number: int, lines: list[str]) -> PdfPage:
    return PdfPage(page_number=number, text="\n".join(lines), lines=lines)


class TestChunkParsedPdf:
    def test_preserves_real_page_numbers(self):
        parsed = ParsedPdf(
            source_path="x.pdf",
            page_count=2,
            pages=[
                _page(1, ["1. INTRODUCTION", "Some intro text about the product."]),
                _page(2, ["2. FEATURES", "Some feature text on page two."]),
            ],
            repeated_lines=set(),
            scanned_page_numbers=[],
        )
        chunks = chunk_parsed_pdf(parsed, "manual.pdf")
        pages_seen = {c.page_number for c in chunks}
        assert 1 in pages_seen
        assert 2 in pages_seen

    def test_associates_text_with_nearest_heading(self):
        parsed = ParsedPdf(
            source_path="x.pdf",
            page_count=1,
            pages=[_page(1, ["3. CONFIGURATION", "Configuration details go here."])],
            repeated_lines=set(),
            scanned_page_numbers=[],
        )
        chunks = chunk_parsed_pdf(parsed, "manual.pdf")
        assert any(c.section_heading == "3. CONFIGURATION" for c in chunks)

    def test_skips_scanned_pages(self):
        scanned_page = _page(1, ["should not appear"])
        scanned_page.likely_scanned = True
        parsed = ParsedPdf(
            source_path="x.pdf",
            page_count=1,
            pages=[scanned_page],
            repeated_lines=set(),
            scanned_page_numbers=[1],
        )
        chunks = chunk_parsed_pdf(parsed, "manual.pdf")
        assert chunks == []

    def test_removes_repeated_boilerplate_lines(self):
        boilerplate = "Confidential - Symbiot Manual"
        parsed = ParsedPdf(
            source_path="x.pdf",
            page_count=2,
            pages=[
                _page(1, [boilerplate, "1. INTRO", "real content one"]),
                _page(2, [boilerplate, "2. NEXT", "real content two"]),
            ],
            repeated_lines={boilerplate},
            scanned_page_numbers=[],
        )
        chunks = chunk_parsed_pdf(parsed, "manual.pdf")
        combined_text = " ".join(c.chunk_text for c in chunks)
        assert boilerplate not in combined_text
        assert "real content one" in combined_text


class TestBuildChunkRecords:
    def test_chunk_ids_are_unique_and_hash_reflects_document(self):
        parsed = ParsedPdf(
            source_path="x.pdf",
            page_count=1,
            pages=[_page(1, ["1. A", "text a", "2. B", "text b"])],
            repeated_lines=set(),
            scanned_page_numbers=[],
        )
        raw_chunks = chunk_parsed_pdf(parsed, "manual.pdf")
        records = build_chunk_records(
            raw_chunks,
            source_title="Manual",
            source_version=None,
            source_date=None,
            document_hash="deadbeef" * 8,
        )
        ids = [r["chunk_id"] for r in records]
        assert len(ids) == len(set(ids))
        assert all(r["document_hash"] == "deadbeef" * 8 for r in records)
        assert all(r["trust_namespace"] == "trusted_product_knowledge" for r in records)
