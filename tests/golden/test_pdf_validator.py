"""Tests for PDF structural/quality validation, using small synthetic PDFs
built with PyMuPDF - no LibreOffice dependency."""

import fitz

from app.output.pdf_validator import validate_pdf


def _write_pdf(path, pages_lines: list[list[str]]) -> None:
    doc = fitz.open()
    for lines in pages_lines:
        page = doc.new_page()
        y = 72
        for line in lines:
            page.insert_text((72, y), line, fontsize=11)
            y += 14
    doc.save(path)
    doc.close()


class TestValidatePdf:
    def test_valid_pdf_with_all_headers_passes(self, tmp_path):
        path = tmp_path / "ok.pdf"
        _write_pdf(
            path,
            [["S/No. SYSTEM REQUIREMENTS Compliance Comments", "1 A requirement YES A comment"]],
        )
        result = validate_pdf(path, expected_requirement_count=1)
        assert result.is_valid
        assert result.checks["headers_present"]
        assert result.checks["four_columns_together"]

    def test_missing_headers_fails(self, tmp_path):
        path = tmp_path / "bad.pdf"
        _write_pdf(path, [["Just some random content with no headers at all."]])
        result = validate_pdf(path)
        assert not result.is_valid
        assert result.checks["headers_present"] is False

    def test_zero_byte_file_fails(self, tmp_path):
        path = tmp_path / "empty.pdf"
        path.write_bytes(b"")
        result = validate_pdf(path)
        assert not result.is_valid
        assert result.checks["file_size"] is False

    def test_nonexistent_file_fails(self, tmp_path):
        result = validate_pdf(tmp_path / "does_not_exist.pdf")
        assert not result.is_valid
        assert result.checks["file_exists"] is False

    def test_blank_page_is_detected(self, tmp_path):
        path = tmp_path / "blank_page.pdf"
        doc = fitz.open()
        page1 = doc.new_page()
        page1.insert_text((72, 72), "S/No. SYSTEM REQUIREMENTS Compliance Comments", fontsize=11)
        doc.new_page()  # completely blank second page
        doc.save(path)
        doc.close()

        result = validate_pdf(path)
        assert not result.is_valid
        assert result.checks["no_blank_pages"] is False

    def test_status_word_count_below_expected_fails(self, tmp_path):
        path = tmp_path / "undercount.pdf"
        _write_pdf(
            path,
            [["S/No. SYSTEM REQUIREMENTS Compliance Comments", "1 A requirement YES a comment"]],
        )
        result = validate_pdf(path, expected_requirement_count=5)
        assert not result.is_valid
        assert result.checks["status_count_matches"] is False

    def test_hidden_audit_leak_is_detected(self, tmp_path):
        path = tmp_path / "leak.pdf"
        _write_pdf(
            path,
            [
                [
                    "S/No. SYSTEM REQUIREMENTS Compliance Comments",
                    "Decision Rationale _Evidence_Audit leaked content",
                ]
            ],
        )
        result = validate_pdf(path)
        assert not result.is_valid
        assert result.checks["no_hidden_audit_leak"] is False
