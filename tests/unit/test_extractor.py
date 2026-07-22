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
                "6. WARRANTY",
            ],
        )
        requirements = extract_from_pdf(str(pdf_path), "rfp.pdf")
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
                "6. WARRANTY",
                "6.1. This should not be extracted as a system requirement.",
            ],
        )
        requirements = extract_from_pdf(str(pdf_path), "rfp2.pdf")
        assert len(requirements) == 1

    def test_bullet_continuation_is_appended_to_parent_clause(self, tmp_path):
        pdf_path = tmp_path / "rfp3.pdf"
        _write_pdf(
            pdf_path,
            [
                "3. SYSTEM REQUIREMENTS",
                "3.1. Standards compliance shall include:",
                "IEC 62053 Series",
                "ISO 4064",
                "6. WARRANTY",
            ],
        )
        requirements = extract_from_pdf(str(pdf_path), "rfp3.pdf")
        assert len(requirements) == 1
        assert "IEC 62053" in requirements[0].original_text
        assert "ISO 4064" in requirements[0].original_text

    def test_source_page_is_preserved(self, tmp_path):
        pdf_path = tmp_path / "rfp4.pdf"
        _write_pdf(pdf_path, ["3. SYSTEM REQUIREMENTS", "3.1. A requirement.", "6. WARRANTY"])
        requirements = extract_from_pdf(str(pdf_path), "rfp4.pdf")
        assert requirements[0].source_page == 1


class TestExtractFromXlsxTemplate:
    @_requires_template
    def test_extracts_fifteen_requirements_from_real_template(self):
        requirements = extract_from_xlsx(str(_TEMPLATE_PATH), "Ethiopia tender.xlsx")
        assert len(requirements) == 15
        assert requirements[0].sequence_number == 1
        assert requirements[0].section_number == "3.1"
        assert "System Overview" in requirements[0].original_text
        assert requirements[0].source_sheet == "SYSTEM REQUIREMENTS"


class TestExtractRequirementsDispatch:
    def test_rejects_unsupported_extension(self, tmp_path):
        bad_file = tmp_path / "notes.txt"
        bad_file.write_text("hello")
        with pytest.raises(ValueError):
            extract_requirements(str(bad_file), "notes.txt")
