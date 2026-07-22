"""Exports the filled compliance workbook to PDF via LibreOffice Calc headless.

The XLSX deliverable keeps every original template sheet (Breakdown, Other
Req., Communication, Price Schedule, etc.) plus the hidden _Evidence_Audit
sheet, per the template-preservation rule. For the PDF specifically, we build
a throwaway single-sheet copy containing only the completed SYSTEM
REQUIREMENTS sheet, so the PDF can never contain extra worksheets or the
hidden audit sheet regardless of how LibreOffice's default multi-sheet export
behaves.
"""

import logging
import shutil
import subprocess
import tempfile
from pathlib import Path

import openpyxl

from app.output.template_filler import SHEET_NAME

logger = logging.getLogger(__name__)


class PdfExportError(RuntimeError):
    pass


def soffice_binary() -> str | None:
    return shutil.which("soffice") or shutil.which("libreoffice")


def soffice_available() -> bool:
    return soffice_binary() is not None


def _build_single_sheet_copy(xlsx_path: Path, tmp_dir: Path) -> Path:
    wb = openpyxl.load_workbook(xlsx_path)
    if SHEET_NAME not in wb.sheetnames:
        raise PdfExportError(f"Workbook is missing the '{SHEET_NAME}' worksheet")
    for name in list(wb.sheetnames):
        if name != SHEET_NAME:
            del wb[name]
    single_sheet_path = tmp_dir / "print_export.xlsx"
    wb.save(single_sheet_path)
    return single_sheet_path


def export_xlsx_to_pdf(xlsx_path: Path, output_pdf_path: Path, timeout: int = 120) -> Path:
    binary = soffice_binary()
    if not binary:
        raise PdfExportError(
            "LibreOffice ('soffice'/'libreoffice') was not found on PATH - PDF export "
            "requires it to be installed in the runtime image."
        )

    output_pdf_path.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory() as tmp_dir_str:
        tmp_dir = Path(tmp_dir_str)
        single_sheet_copy = _build_single_sheet_copy(xlsx_path, tmp_dir)

        cmd = [
            binary,
            "--headless",
            "--norestore",
            "--convert-to",
            "pdf:calc_pdf_Export",
            "--outdir",
            str(tmp_dir),
            str(single_sheet_copy),
        ]
        logger.info("Running LibreOffice export: %s", " ".join(cmd))
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)

        expected = tmp_dir / (single_sheet_copy.stem + ".pdf")
        if result.returncode != 0 or not expected.exists():
            raise PdfExportError(
                f"LibreOffice conversion failed (exit {result.returncode}): "
                f"stdout={result.stdout!r} stderr={result.stderr!r}"
            )
        shutil.copyfile(expected, output_pdf_path)

    return output_pdf_path
