"""Extracts CustomerRequirement objects from an uploaded PDF, DOCX, or XLSX,
preserving original wording, clause numbering, order, and source location.

For XLSX inputs already shaped like the Ethiopia compliance template, the
existing (already human-curated) requirement text is used as-is rather than
re-derived, per the template-preservation rule.
"""

import re
import uuid
from pathlib import Path

from app.agent.schemas import CustomerRequirement
from app.ingestion.docx_parser import parse_docx
from app.ingestion.pdf_parser import page_text_without_boilerplate, parse_pdf
from app.ingestion.xlsx_parser import parse_compliance_template_rows, parse_generic_xlsx

_CLAUSE_RE = re.compile(r"^(\d+(?:\.\d+){0,3})\.?\s+(\S.*)$")
_TOP_LEVEL_ALLCAPS_RE = re.compile(r"^\d+\.\s+[A-Z][A-Z0-9 ,/&\-]{4,79}$")

_DEFAULT_SECTION_START_HINTS = ("SYSTEM REQUIREMENTS",)
_DEFAULT_SECTION_END_HINTS = ("WARRANTY", "PRICE SCHEDULE", "COMMERCIAL", "PAYMENT TERMS")


class SectionStack:
    """Tracks nested clause numbers (e.g. '5', '5.1', '5.1.2') to derive a
    requirement's parent section heading."""

    def __init__(self) -> None:
        self._stack: list[tuple[int, str]] = []

    def parent_for(self, depth: int) -> str | None:
        while self._stack and self._stack[-1][0] >= depth:
            self._stack.pop()
        return self._stack[-1][1] if self._stack else None

    def push(self, depth: int, heading: str) -> None:
        self._stack.append((depth, heading))


def _clause_depth(number: str) -> int:
    return number.count(".") + 1


def _make_requirement(
    *,
    sequence_number: int,
    section_number: str | None,
    parent_section: str | None,
    text_lines: list[str],
    source_file: str,
    source_page: int | None,
    source_sheet: str | None = None,
    source_cell: str | None = None,
) -> CustomerRequirement:
    original_text = " ".join(t for t in text_lines if t).strip()
    normalized_text = re.sub(r"\s+", " ", original_text).strip()
    return CustomerRequirement(
        requirement_id=str(uuid.uuid4()),
        sequence_number=sequence_number,
        section_number=section_number,
        parent_section=parent_section,
        original_text=original_text,
        normalized_text=normalized_text,
        source_file=source_file,
        source_page=source_page,
        source_sheet=source_sheet,
        source_cell=source_cell,
        atomic_claims=[],
    )


def _extract_from_lines(
    lines_with_pages: list[tuple[str, int | None]], source_file: str
) -> list[CustomerRequirement]:
    """Shared clause-grouping logic for PDF and DOCX line streams: a numbered
    clause line starts a new requirement; subsequent unnumbered lines
    (including bullets) are continuation text of that requirement."""
    requirements: list[CustomerRequirement] = []
    stack = SectionStack()

    in_section = False
    found_any_boundary = any(
        any(hint in line.upper() for hint in _DEFAULT_SECTION_START_HINTS) for line, _ in lines_with_pages
    )

    current_lines: list[str] = []
    current_number: str | None = None
    current_page: int | None = None
    current_parent: str | None = None
    sequence = 0

    def flush():
        nonlocal current_lines, current_number, current_page, current_parent, sequence
        if current_lines:
            sequence += 1
            requirements.append(
                _make_requirement(
                    sequence_number=sequence,
                    section_number=current_number,
                    parent_section=current_parent,
                    text_lines=current_lines,
                    source_file=source_file,
                    source_page=current_page,
                )
            )
        current_lines = []
        current_number = None
        current_page = None

    for line, page in lines_with_pages:
        upper = line.upper()
        if found_any_boundary and not in_section:
            if any(hint in upper for hint in _DEFAULT_SECTION_START_HINTS):
                in_section = True
            continue
        if in_section and any(hint in upper for hint in _DEFAULT_SECTION_END_HINTS):
            break

        match = _CLAUSE_RE.match(line)
        if match:
            flush()
            current_number = match.group(1)
            depth = _clause_depth(current_number)
            current_parent = stack.parent_for(depth)
            stack.push(depth, line)
            current_lines = [line]
            current_page = page
            continue

        if _TOP_LEVEL_ALLCAPS_RE.match(line):
            # A bare top-level heading (e.g. "5. MONITORING AND DATA
            # MANAGEMENT SYSTEM") with no immediate body - track it but do
            # not start a numbered requirement for it alone.
            continue

        if current_number is not None or (not found_any_boundary):
            if current_page is None:
                current_page = page
            current_lines.append(line)

    flush()
    return requirements


def extract_from_pdf(path: str, source_filename: str) -> list[CustomerRequirement]:
    parsed = parse_pdf(path)
    lines_with_pages: list[tuple[str, int | None]] = []
    for page in parsed.pages:
        if page.likely_scanned:
            continue
        text = page_text_without_boilerplate(page, parsed.repeated_lines)
        for line in text.splitlines():
            line = line.strip()
            if line:
                lines_with_pages.append((line, page.page_number))
    return _extract_from_lines(lines_with_pages, source_filename)


def extract_from_docx(path: str, source_filename: str) -> list[CustomerRequirement]:
    parsed = parse_docx(path)
    lines_with_pages = [(block.text, None) for block in parsed.blocks]
    return _extract_from_lines(lines_with_pages, source_filename)


def extract_from_xlsx(path: str, source_filename: str) -> list[CustomerRequirement]:
    """Prefer the Ethiopia compliance-template layout (pre-curated requirement
    text); fall back to generic column detection for other workbooks."""
    template_rows = parse_compliance_template_rows(path)
    if template_rows:
        requirements = []
        for row in template_rows:
            requirements.append(
                CustomerRequirement(
                    requirement_id=str(uuid.uuid4()),
                    sequence_number=row.sequence_number,
                    section_number=row.section_number,
                    parent_section=None,
                    original_text=row.combined_text,
                    normalized_text=re.sub(r"\s+", " ", row.combined_text).strip(),
                    source_file=source_filename,
                    source_page=None,
                    source_sheet=row.sheet_name,
                    source_cell=f"A{row.first_row}:B{row.last_row}",
                    atomic_claims=[],
                )
            )
        return requirements

    parsed = parse_generic_xlsx(path)
    return [
        CustomerRequirement(
            requirement_id=str(uuid.uuid4()),
            sequence_number=r.sequence_number,
            section_number=None,
            parent_section=None,
            original_text=r.text,
            normalized_text=re.sub(r"\s+", " ", r.text).strip(),
            source_file=source_filename,
            source_page=None,
            source_sheet=r.sheet_name,
            source_cell=r.cell,
            atomic_claims=[],
        )
        for r in parsed.requirements
    ]


def extract_requirements(path: str, original_filename: str) -> list[CustomerRequirement]:
    suffix = Path(original_filename).suffix.lower()
    if suffix == ".pdf":
        return extract_from_pdf(path, original_filename)
    if suffix == ".docx":
        return extract_from_docx(path, original_filename)
    if suffix in (".xlsx", ".xlsm"):
        return extract_from_xlsx(path, original_filename)
    raise ValueError(f"Unsupported file extension for requirement extraction: {suffix}")
