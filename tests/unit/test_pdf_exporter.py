"""Unit tests for the PDF exporter's single-sheet extraction logic, with the
soffice subprocess call mocked out (LibreOffice isn't installed on this host)."""

from unittest.mock import MagicMock, patch

import openpyxl
import pytest

from app.output.pdf_exporter import PdfExportError, _build_single_sheet_copy, export_xlsx_to_pdf


def _make_workbook(path):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "SYSTEM REQUIREMENTS"
    ws["A1"] = "S/No."
    wb.create_sheet("Other Sheet")
    wb.create_sheet("_Evidence_Audit")
    wb.save(path)


class TestBuildSingleSheetCopy:
    def test_keeps_only_system_requirements_sheet(self, tmp_path):
        xlsx_path = tmp_path / "filled.xlsx"
        _make_workbook(xlsx_path)

        copy_path = _build_single_sheet_copy(xlsx_path, tmp_path)
        wb = openpyxl.load_workbook(copy_path)
        assert wb.sheetnames == ["SYSTEM REQUIREMENTS"]

    def test_raises_if_sheet_missing(self, tmp_path):
        xlsx_path = tmp_path / "bad.xlsx"
        wb = openpyxl.Workbook()
        wb.active.title = "Wrong Sheet"
        wb.save(xlsx_path)

        with pytest.raises(PdfExportError):
            _build_single_sheet_copy(xlsx_path, tmp_path)


class TestExportXlsxToPdf:
    def test_raises_when_soffice_not_found(self, tmp_path):
        xlsx_path = tmp_path / "filled.xlsx"
        _make_workbook(xlsx_path)
        with (
            patch("app.output.pdf_exporter.soffice_binary", return_value=None),
            pytest.raises(PdfExportError),
        ):
            export_xlsx_to_pdf(xlsx_path, tmp_path / "out.pdf")

    def test_raises_on_nonzero_exit_code(self, tmp_path):
        xlsx_path = tmp_path / "filled.xlsx"
        _make_workbook(xlsx_path)
        fake_result = MagicMock(returncode=1, stdout="", stderr="boom")
        with (
            patch("app.output.pdf_exporter.soffice_binary", return_value="/usr/bin/soffice"),
            patch("app.output.pdf_exporter.subprocess.run", return_value=fake_result),
            pytest.raises(PdfExportError),
        ):
            export_xlsx_to_pdf(xlsx_path, tmp_path / "out.pdf")
