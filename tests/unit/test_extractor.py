"""Unit tests for requirement extraction (PDF/DOCX/XLSX)."""

from pathlib import Path

import fitz
import pytest

from app.compliance.extractor import extract_from_pdf, extract_from_xlsx, extract_requirements
from app.config import get_settings

_TEMPLATE_PATH = get_settings().template_path
_requires_template = pytest.mark.skipif(
    not _TEMPLATE_PATH.is_file(), reason="private_assets/templates/Ethiopia tender.xlsx not present"
)


def _write_pdf(path: Path, lines: list[str]) -> None:
    doc = fitz.open()
    page = doc.new_page()
    y = 72
    for line in lines:
        page.insert_text((72, y), line, fontsize=11)
        y += 14
    doc.save(path)
    doc.close()


class TestExtractFromPdf:
    def test_preserves_order_and_numbering(self, tmp_path):
        pdf_path = tmp_path / "rfp.pdf"
        _write_pdf(
            pdf_path,
            [
                "3. SYSTEM REQUIREMENTS",
                "3.1. First requirement text.",
                "3.2. Second requirement text.",
                "3.3. Third requirement text.",
                "PRICE SCHEDULE",
            ],
        )
        requirements, _coverage = extract_from_pdf(str(pdf_path), "rfp.pdf")
        assert [r.section_number for r in requirements] == ["3.1", "3.2", "3.3"]
        assert [r.sequence_number for r in requirements] == [1, 2, 3]
        assert "First requirement" in requirements[0].original_text

    def test_stops_before_next_top_level_section(self, tmp_path):
        pdf_path = tmp_path / "rfp2.pdf"
        _write_pdf(
            pdf_path,
            [
                "3. SYSTEM REQUIREMENTS",
                "3.1. A requirement.",
                "PRICE SCHEDULE",
                "6.1. This should not be extracted as a system requirement.",
            ],
        )
        requirements, coverage = extract_from_pdf(str(pdf_path), "rfp2.pdf")
        assert len(requirements) == 1
        assert coverage.end_boundary_hit is True

    def test_bullet_continuation_is_appended_to_parent_clause(self, tmp_path):
        pdf_path = tmp_path / "rfp3.pdf"
        _write_pdf(
            pdf_path,
            [
                "3. SYSTEM REQUIREMENTS",
                "3.1. Standards compliance shall include:",
                "IEC 62053 Series",
                "ISO 4064",
                "PRICE SCHEDULE",
            ],
        )
        requirements, _coverage = extract_from_pdf(str(pdf_path), "rfp3.pdf")
        assert len(requirements) == 1
        assert "IEC 62053" in requirements[0].original_text
        assert "ISO 4064" in requirements[0].original_text

    def test_source_page_is_preserved(self, tmp_path):
        pdf_path = tmp_path / "rfp4.pdf"
        _write_pdf(pdf_path, ["3. SYSTEM REQUIREMENTS", "3.1. A requirement.", "PRICE SCHEDULE"])
        requirements, _coverage = extract_from_pdf(str(pdf_path), "rfp4.pdf")
        assert requirements[0].source_page == 1

    def test_bare_clause_number_on_own_line_merges_with_next_line(self, tmp_path):
        pdf_path = tmp_path / "rfp5.pdf"
        _write_pdf(
            pdf_path,
            [
                "3. SYSTEM REQUIREMENTS",
                "3.1.",
                "Project Overview",
                "This document outlines the scope of work.",
                "3.2.",
                "Compliance Standards",
                "PRICE SCHEDULE",
            ],
        )
        requirements, _coverage = extract_from_pdf(str(pdf_path), "rfp5.pdf")
        assert [r.section_number for r in requirements] == ["3.1", "3.2"]
        assert "Project Overview" in requirements[0].original_text
        assert "This document outlines" in requirements[0].original_text
        assert "Compliance Standards" in requirements[1].original_text

    def test_coverage_warning_when_no_end_boundary_found(self, tmp_path):
        pdf_path = tmp_path / "rfp6.pdf"
        _write_pdf(pdf_path, ["3. SYSTEM REQUIREMENTS", "3.1. A requirement with no closing section."])
        requirements, coverage = extract_from_pdf(str(pdf_path), "rfp6.pdf")
        assert len(requirements) == 1
        assert coverage.end_boundary_hit is False
        assert coverage.start_boundary_found is True


class TestBareContainerHeadingFilter:
    """A clause line that never accumulates any body of its own before a
    strictly deeper child clause starts right after it is a container title,
    not a testable requirement (e.g. "2. Scope of the work" before "2.1...",
    or "5.1. Hosting, Database, and Infrastructure" before "5.1.1..."). This
    must fire at every nesting depth, not just top-level - see the sequence
    from app/compliance/extractor.py's regression against the real Bole
    Airport RFP, where a depth-1-only version of this filter missed
    depth-2+ containers like "5.4. Functional Application Requirements"."""

    def test_drops_bare_top_level_heading_before_child_clauses(self, tmp_path):
        pdf_path = tmp_path / "rfp7.pdf"
        _write_pdf(
            pdf_path,
            [
                "3. SYSTEM REQUIREMENTS",
                "2. Scope of the work",
                "2.1. Project Overview covers the design and installation.",
                "2.2. Principal Activities are listed below.",
                "PRICE SCHEDULE",
            ],
        )
        requirements, _coverage = extract_from_pdf(str(pdf_path), "rfp7.pdf")
        assert [r.section_number for r in requirements] == ["2.1", "2.2"]

    def test_drops_bare_subsection_heading_before_deeper_child_clauses(self, tmp_path):
        pdf_path = tmp_path / "rfp8.pdf"
        _write_pdf(
            pdf_path,
            [
                "3. SYSTEM REQUIREMENTS",
                "5.1. Hosting, Database, and Infrastructure",
                "5.1.1. Data sovereignty must be maintained at all times.",
                "5.1.2. The database platform must be enterprise-grade.",
                "PRICE SCHEDULE",
            ],
        )
        requirements, _coverage = extract_from_pdf(str(pdf_path), "rfp8.pdf")
        assert [r.section_number for r in requirements] == ["5.1.1", "5.1.2"]

    def test_keeps_short_leaf_clause_with_no_children(self, tmp_path):
        """A short clause is only dropped when a deeper clause immediately
        follows it - a genuinely short, standalone (childless) requirement
        must survive so the filter cannot be mistaken for a blanket length cut."""
        pdf_path = tmp_path / "rfp9.pdf"
        _write_pdf(
            pdf_path,
            [
                "3. SYSTEM REQUIREMENTS",
                "5. All supplied meters shall be new.",
                "6. Warranty terms apply as stated below.",
                "PRICE SCHEDULE",
            ],
        )
        requirements, _coverage = extract_from_pdf(str(pdf_path), "rfp9.pdf")
        assert [r.section_number for r in requirements] == ["5", "6"]

    def test_keeps_long_top_level_clause_even_when_followed_by_a_child(self, tmp_path):
        """Mirrors the real RFP's '5. MONITORING...' -> '5.1. Hosting...'
        transition: the parent has real merged content and must survive even
        though a child immediately follows it; the short child container
        heading is still dropped."""
        pdf_path = tmp_path / "rfp10.pdf"
        _write_pdf(
            pdf_path,
            [
                "3. SYSTEM REQUIREMENTS",
                "5. MONITORING AND DATA MANAGEMENT SYSTEM The system shall provide a "
                "Web-Hosted, unified platform to collect, store, visualize, and analyze "
                "real-time electricity and water usage.",
                "5.1. Hosting, Database, and Infrastructure",
                "5.1.1. Data sovereignty must be maintained at all times.",
                "PRICE SCHEDULE",
            ],
        )
        requirements, _coverage = extract_from_pdf(str(pdf_path), "rfp10.pdf")
        assert [r.section_number for r in requirements] == ["5", "5.1.1"]
        assert "MONITORING AND DATA MANAGEMENT SYSTEM" in requirements[0].original_text

    def test_keeps_bare_looking_heading_at_end_of_document(self, tmp_path):
        """No clause follows the last line in the document, so there is no
        signal that it was a container for children it never got to
        introduce - it must not be dropped just for being short."""
        pdf_path = tmp_path / "rfp11.pdf"
        _write_pdf(
            pdf_path,
            [
                "3. SYSTEM REQUIREMENTS",
                "3.1. A real requirement.",
                "4. Closing Remarks",
            ],
        )
        requirements, _coverage = extract_from_pdf(str(pdf_path), "rfp11.pdf")
        assert [r.section_number for r in requirements] == ["3.1", "4"]

    def test_sequence_numbers_stay_contiguous_after_dropping_containers(self, tmp_path):
        pdf_path = tmp_path / "rfp12.pdf"
        _write_pdf(
            pdf_path,
            [
                "3. SYSTEM REQUIREMENTS",
                "2. Scope of the work",
                "2.1. First real requirement.",
                "5.1. Hosting, Database, and Infrastructure",
                "5.1.1. Second real requirement.",
                "2.2. Third real requirement.",
                "PRICE SCHEDULE",
            ],
        )
        requirements, _coverage = extract_from_pdf(str(pdf_path), "rfp12.pdf")
        assert [r.sequence_number for r in requirements] == [1, 2, 3]


class TestExtractFromXlsxTemplate:
    @_requires_template
    def test_extracts_requirements_from_real_template(self):
        requirements, coverage = extract_from_xlsx(str(_TEMPLATE_PATH), "Ethiopia tender.xlsx")
        assert len(requirements) >= 15
        assert requirements[0].sequence_number == 1
        assert requirements[0].section_number == "3.1"
        assert "System Overview" in requirements[0].original_text
        assert requirements[0].source_sheet == "SYSTEM REQUIREMENTS"
        assert coverage.warning() is None


class TestExtractRequirementsDispatch:
    def test_rejects_unsupported_extension(self, tmp_path):
        bad_file = tmp_path / "notes.txt"
        bad_file.write_text("hello")
        with pytest.raises(ValueError):
            extract_requirements(str(bad_file), "notes.txt")
