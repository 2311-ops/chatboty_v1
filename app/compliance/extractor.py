"""Extracts CustomerRequirement objects from an uploaded PDF, DOCX, or XLSX,
preserving original wording, clause numbering, order, and source location.

For XLSX inputs already shaped like the Ethiopia compliance template, the
existing (already human-curated) requirement text is used as-is rather than
re-derived, per the template-preservation rule.
"""

import re
import uuid
from dataclasses import dataclass
from pathlib import Path

from app.agent.schemas import CustomerRequirement
from app.compliance.scope_classifier import classify_requirement_scope
from app.ingestion.docx_parser import parse_docx
from app.ingestion.pdf_parser import page_text_without_boilerplate, parse_pdf
from app.ingestion.xlsx_parser import parse_compliance_template_rows, parse_generic_xlsx


@dataclass
class ExtractionCoverage:
    """Signals whether extraction plausibly captured the whole requirements
    section, so a truncation bug (like the one that shipped for a while - see
    git history) surfaces immediately instead of silently dropping content."""

    requirement_count: int
    start_boundary_found: bool
    end_boundary_hit: bool
    last_source_page: int | None
    total_pages: int | None

    def warning(self) -> str | None:
        if not self.requirement_count:
            return None
        if self.total_pages is not None and self.last_source_page is not None and not self.end_boundary_hit:
            pages_short = self.total_pages - self.last_source_page
            if pages_short > 2:
                return (
                    f"Extraction stopped at page {self.last_source_page} of {self.total_pages} "
                    "without finding a clear end-of-requirements heading (e.g. price schedule, "
                    "evaluation criteria). Content near the end of the document may not have been "
                    "captured - review the source document to confirm nothing important was missed."
                )
        if not self.start_boundary_found:
            return (
                "No 'System Requirements' or 'Technical Specification' heading was found in this "
                "document, so the entire document was scanned for numbered clauses. Compare the "
                "extracted requirement count against the source document to confirm this looks complete."
            )
        return None

_CLAUSE_RE = re.compile(r"^(\d+(?:\.\d+){0,3})\.?\s+(\S.*)$")
_TOP_LEVEL_ALLCAPS_RE = re.compile(r"^\d+\.\s+[A-Z][A-Z0-9 ,/&\-]{4,79}$")
# Some source documents render a sub-clause number on its own line, with the
# heading text on the following line (e.g. "2.1." then "Project Overview" as
# two separate lines) instead of "2.1. Project Overview" on one line. Require
# at least one dot (depth >= 2) so this never matches a bare top-level number
# or an isolated digit that happens to appear in table/spec content.
_BARE_CLAUSE_NUMBER_RE = re.compile(r"^(\d+\.\d+(?:\.\d+){0,2})\.?$")
# A clause at ANY depth ("2", "3.2", "5.4" - not just top-level "2") whose
# flushed text is this short, AND whose flush was triggered by a strictly
# DEEPER child clause starting immediately after it, never accumulated any
# body content of its own - it's a bare container title that exists only to
# introduce its numbered children ("2. Scope of the work" before "2.1...",
# "5.1. Hosting, Database, and Infrastructure" before "5.1.1..."), not a
# testable requirement. This must check depth generically, not just
# top-level: the exact same bare-container pattern recurs at every nesting
# level in real tenders, and restricting it to depth 1 previously left
# depth-2+ containers like "5.4. Functional Application Requirements" in the
# output, which the classifier then answered against generic/irrelevant
# evidence (see the "GENERAL TECHNICAL REQUIREMENTS" spurious-YES case).
# Genuine short LEAF clauses (no children following) are unaffected since
# they're never followed by a deeper clause. Genuine clauses with real
# content merged onto the same source line (e.g. "6. WARRANTY The successful
# bidder shall warrant...") run far longer than this and are kept regardless
# of what follows.
_BARE_CONTAINER_HEADING_MAX_CHARS = 60

_DEFAULT_SECTION_START_HINTS = ("SYSTEM REQUIREMENTS", "TECHNICAL SPECIFICATION")
_DEFAULT_SECTION_END_HINTS = (
    "PRICE SCHEDULE",
    "PAYMENT TERMS",
    "EVALUATION AND QUALIFICATION CRITERIA",
    "EVALUATION CRITERIA",
)
# Boundary hints only count on short, heading-like lines - a long body sentence
# that happens to contain a hint word (e.g. "...must be commercially supported..."
# matching a "COMMERCIAL" hint) must never be mistaken for a section header.
_BOUNDARY_HEADING_MAX_CHARS = 80


def _matches_boundary(line: str, hints: tuple[str, ...]) -> bool:
    if len(line) > _BOUNDARY_HEADING_MAX_CHARS:
        return False
    upper = line.upper()
    return any(hint in upper for hint in hints)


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
        requirement_category=classify_requirement_scope(original_text),
        atomic_claims=[],
    )


def _extract_from_lines(
    lines_with_pages: list[tuple[str, int | None]], source_file: str
) -> tuple[list[CustomerRequirement], ExtractionCoverage]:
    """Shared clause-grouping logic for PDF and DOCX line streams: a numbered
    clause line starts a new requirement; subsequent unnumbered lines
    (including bullets) are continuation text of that requirement."""
    requirements: list[CustomerRequirement] = []
    stack = SectionStack()

    in_section = False
    end_boundary_hit = False
    found_any_boundary = any(
        _matches_boundary(line, _DEFAULT_SECTION_START_HINTS) for line, _ in lines_with_pages
    )

    current_lines: list[str] = []
    current_number: str | None = None
    current_page: int | None = None
    current_parent: str | None = None
    pending_number: str | None = None
    sequence = 0

    def flush(next_clause_depth: int | None = None):
        nonlocal current_lines, current_number, current_page, current_parent, sequence
        if current_lines:
            candidate = _make_requirement(
                sequence_number=sequence + 1,
                section_number=current_number,
                parent_section=current_parent,
                text_lines=current_lines,
                source_file=source_file,
                source_page=current_page,
            )
            followed_by_child_clause = (
                current_number is not None
                and next_clause_depth is not None
                and next_clause_depth > _clause_depth(current_number)
            )
            is_bare_container_heading = (
                followed_by_child_clause
                and len(candidate.normalized_text) <= _BARE_CONTAINER_HEADING_MAX_CHARS
            )
            if not is_bare_container_heading:
                sequence += 1
                requirements.append(candidate)
        current_lines = []
        current_number = None
        current_page = None

    for line, page in lines_with_pages:
        if found_any_boundary and not in_section:
            if _matches_boundary(line, _DEFAULT_SECTION_START_HINTS):
                in_section = True
            continue
        if in_section and _matches_boundary(line, _DEFAULT_SECTION_END_HINTS):
            end_boundary_hit = True
            break

        if pending_number is not None:
            # Previous line was a bare clause number (e.g. "2.1.") whose
            # heading text the source document rendered on this next line.
            merged = f"{pending_number}. {line}"
            flush(next_clause_depth=_clause_depth(pending_number))
            current_number = pending_number
            depth = _clause_depth(current_number)
            current_parent = stack.parent_for(depth)
            stack.push(depth, merged)
            current_lines = [merged]
            current_page = page
            pending_number = None
            continue

        bare_match = _BARE_CLAUSE_NUMBER_RE.match(line)
        if bare_match:
            pending_number = bare_match.group(1)
            continue

        match = _CLAUSE_RE.match(line)
        if match:
            flush(next_clause_depth=_clause_depth(match.group(1)))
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
    last_source_page = requirements[-1].source_page if requirements else None
    coverage = ExtractionCoverage(
        requirement_count=len(requirements),
        start_boundary_found=found_any_boundary,
        end_boundary_hit=end_boundary_hit,
        last_source_page=last_source_page,
        total_pages=None,
    )
    return requirements, coverage


def extract_from_pdf(path: str, source_filename: str) -> tuple[list[CustomerRequirement], ExtractionCoverage]:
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
    requirements, coverage = _extract_from_lines(lines_with_pages, source_filename)
    coverage.total_pages = len(parsed.pages)
    return requirements, coverage


def extract_from_docx(path: str, source_filename: str) -> tuple[list[CustomerRequirement], ExtractionCoverage]:
    parsed = parse_docx(path)
    lines_with_pages = [(block.text, None) for block in parsed.blocks]
    return _extract_from_lines(lines_with_pages, source_filename)


def extract_from_xlsx(path: str, source_filename: str) -> tuple[list[CustomerRequirement], ExtractionCoverage]:
    """Prefer the Ethiopia compliance-template layout (pre-curated requirement
    text); fall back to generic column detection for other workbooks. A full
    worksheet read has no truncation risk the way section-boundary scanning
    of a PDF/DOCX does, so coverage is trivially complete here."""
    template_rows = parse_compliance_template_rows(path)
    if template_rows:
        requirements = [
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
                requirement_category=classify_requirement_scope(row.combined_text),
                atomic_claims=[],
            )
            for row in template_rows
        ]
    else:
        parsed = parse_generic_xlsx(path)
        requirements = [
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
                requirement_category=classify_requirement_scope(r.text),
                atomic_claims=[],
            )
            for r in parsed.requirements
        ]

    coverage = ExtractionCoverage(
        requirement_count=len(requirements),
        start_boundary_found=True,
        end_boundary_hit=True,
        last_source_page=None,
        total_pages=None,
    )
    return requirements, coverage


def extract_requirements(
    path: str, original_filename: str
) -> tuple[list[CustomerRequirement], ExtractionCoverage]:
    suffix = Path(original_filename).suffix.lower()
    if suffix == ".pdf":
        return extract_from_pdf(path, original_filename)
    if suffix == ".docx":
        return extract_from_docx(path, original_filename)
    if suffix in (".xlsx", ".xlsm"):
        return extract_from_xlsx(path, original_filename)
    raise ValueError(f"Unsupported file extension for requirement extraction: {suffix}")
