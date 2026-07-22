"""Structural validation of a generated compliance PDF.

A PDF returning LibreOffice exit code 0 is not, by itself, evidence of a
usable document - this module actually opens the file, extracts text,
renders pages, and checks the properties a customer deliverable must have.
"""

import re
from dataclasses import dataclass, field
from pathlib import Path

import fitz  # PyMuPDF

REQUIRED_HEADERS = ("S/No.", "SYSTEM REQUIREMENTS", "Compliance", "Comments")
FORBIDDEN_MARKERS = ("_Evidence_Audit", "Decision Rationale", "Knowledge Manifest Version")
_STATUS_WORD_RE = re.compile(r"\b(YES|PARTIALLY|NO)\b")


@dataclass
class PdfValidationResult:
    is_valid: bool = True
    page_count: int = 0
    file_size_bytes: int = 0
    checks: dict[str, bool] = field(default_factory=dict)
    messages: list[str] = field(default_factory=list)
    status_word_count: int = 0

    def fail(self, check: str, message: str) -> None:
        self.checks[check] = False
        self.is_valid = False
        self.messages.append(message)

    def ok(self, check: str) -> None:
        self.checks[check] = True


def _page_is_blank(page: fitz.Page) -> bool:
    text = page.get_text().strip()
    if text:
        return False
    pix = page.get_pixmap(matrix=fitz.Matrix(0.5, 0.5))
    samples = pix.samples
    if not samples:
        return True
    # A perfectly uniform (all-white or all-black) page has ~zero variance.
    total = len(samples)
    mean = sum(samples) / total
    variance = sum((b - mean) ** 2 for b in samples[:: max(1, total // 20000)]) / max(
        1, len(samples[:: max(1, total // 20000)])
    )
    return variance < 1.0


def validate_pdf(pdf_path: Path, expected_requirement_count: int | None = None) -> PdfValidationResult:
    result = PdfValidationResult()

    if not pdf_path.exists():
        result.fail("file_exists", f"PDF does not exist at {pdf_path}")
        return result
    result.file_size_bytes = pdf_path.stat().st_size
    if result.file_size_bytes == 0:
        result.fail("file_size", "PDF file is zero bytes")
        return result
    result.ok("file_exists")
    result.ok("file_size")

    try:
        doc = fitz.open(pdf_path)
    except Exception as exc:
        result.fail("opens", f"PDF could not be opened: {exc}")
        return result
    result.ok("opens")

    with doc:
        result.page_count = doc.page_count
        if result.page_count == 0:
            result.fail("has_pages", "PDF has zero pages")
            return result
        result.ok("has_pages")

        full_text = "\n".join(page.get_text() for page in doc)

        missing_headers = [h for h in REQUIRED_HEADERS if h not in full_text]
        if missing_headers:
            result.fail("headers_present", f"Missing expected header(s): {missing_headers}")
        else:
            result.ok("headers_present")

        page1_text = doc[0].get_text()
        missing_on_page1 = [h for h in REQUIRED_HEADERS if h not in page1_text]
        if missing_on_page1:
            result.fail(
                "four_columns_together",
                f"Not all four column headers appear together on page 1: missing {missing_on_page1}",
            )
        else:
            result.ok("four_columns_together")

        leaked = [m for m in FORBIDDEN_MARKERS if m in full_text]
        if leaked:
            result.fail("no_hidden_audit_leak", f"Hidden audit content leaked into PDF: {leaked}")
        else:
            result.ok("no_hidden_audit_leak")

        blank_pages = [i + 1 for i, page in enumerate(doc) if _page_is_blank(page)]
        if blank_pages:
            result.fail("no_blank_pages", f"Blank page(s) detected: {blank_pages}")
        else:
            result.ok("no_blank_pages")

        result.status_word_count = len(_STATUS_WORD_RE.findall(full_text))
        if expected_requirement_count is not None:
            if result.status_word_count < expected_requirement_count:
                result.fail(
                    "status_count_matches",
                    f"Found {result.status_word_count} status words but expected at least "
                    f"{expected_requirement_count} (one per requirement)",
                )
            else:
                result.ok("status_count_matches")

    return result
