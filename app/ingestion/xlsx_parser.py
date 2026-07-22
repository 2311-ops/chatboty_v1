"""XLSX parsing: generic customer workbooks, and the specific Ethiopia
compliance-template layout (S/No. | SYSTEM REQUIREMENTS | Compliance | Comments).

Macros are never executed - openpyxl.load_workbook never evaluates VBA; we
also never open with keep_vba=True, so any embedded macro project is inert.
"""

import re
from dataclasses import dataclass, field

import openpyxl

_REQUIREMENT_HEADER_HINTS = (
    "requirement",
    "specification",
    "clause",
    "description",
    "system requirements",
)
_COMPLIANCE_HEADER_HINTS = ("compliance", "status")
_COMMENT_HEADER_HINTS = ("comment", "remark", "note")

_SECTION_NUMBER_RE = re.compile(r"^(\d+(?:\.\d+)*)\.?\s")


@dataclass
class SheetColumnGuess:
    sheet_name: str
    header_row: int
    requirement_col: int | None
    compliance_col: int | None
    comment_col: int | None


@dataclass
class RequirementRow:
    """One logical requirement item from the compliance-template layout -
    may span several physical worksheet rows (a numbered row plus
    un-numbered continuation rows), matching how the canonical Ethiopia
    template is authored."""

    sequence_number: int
    combined_text: str
    section_number: str | None
    first_row: int
    last_row: int
    sheet_name: str


def detect_columns(ws) -> SheetColumnGuess:
    """Best-effort header detection for an arbitrary customer workbook."""
    for row_index in range(1, min(ws.max_row, 5) + 1):
        values = [(cell.column, str(cell.value).strip().lower()) for cell in ws[row_index] if cell.value]
        if not values:
            continue
        req_col = next((c for c, v in values if any(h in v for h in _REQUIREMENT_HEADER_HINTS)), None)
        if req_col is None:
            continue
        comp_col = next((c for c, v in values if any(h in v for h in _COMPLIANCE_HEADER_HINTS)), None)
        comment_col = next((c for c, v in values if any(h in v for h in _COMMENT_HEADER_HINTS)), None)
        return SheetColumnGuess(
            sheet_name=ws.title,
            header_row=row_index,
            requirement_col=req_col,
            compliance_col=comp_col,
            comment_col=comment_col,
        )
    return SheetColumnGuess(
        sheet_name=ws.title,
        header_row=1,
        requirement_col=None,
        compliance_col=None,
        comment_col=None,
    )


@dataclass
class GenericXlsxRequirement:
    sequence_number: int
    text: str
    sheet_name: str
    row: int
    cell: str


@dataclass
class ParsedXlsx:
    source_path: str
    sheets_scanned: list[str] = field(default_factory=list)
    requirements: list[GenericXlsxRequirement] = field(default_factory=list)


def parse_generic_xlsx(path: str) -> ParsedXlsx:
    """Read an arbitrary customer requirements workbook: detect the
    requirement column per sheet and read cells in row order."""
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    result = ParsedXlsx(source_path=path)
    sequence = 0
    try:
        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            guess = detect_columns(ws)
            result.sheets_scanned.append(sheet_name)
            if guess.requirement_col is None:
                continue
            for row in ws.iter_rows(min_row=guess.header_row + 1):
                cell = row[guess.requirement_col - 1]
                text = str(cell.value).strip() if cell.value is not None else ""
                if not text:
                    continue
                sequence += 1
                result.requirements.append(
                    GenericXlsxRequirement(
                        sequence_number=sequence,
                        text=text,
                        sheet_name=sheet_name,
                        row=cell.row,
                        cell=cell.coordinate,
                    )
                )
    finally:
        wb.close()
    return result


def parse_compliance_template_rows(path: str, sheet_name: str = "SYSTEM REQUIREMENTS") -> list[RequirementRow]:
    """Parse the canonical Ethiopia-tender layout: column A carries a serial
    number only on the first physical row of each requirement; subsequent
    un-numbered rows are wrapped continuation text belonging to the same
    requirement and are concatenated together."""
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        if sheet_name not in wb.sheetnames:
            return []
        ws = wb[sheet_name]
        rows: list[RequirementRow] = []
        current_texts: list[str] = []
        current_seq: int | None = None
        current_first_row: int | None = None
        current_last_row: int | None = None

        def flush():
            if current_seq is not None and current_texts:
                combined = " ".join(t for t in current_texts if t)
                section_match = _SECTION_NUMBER_RE.match(combined)
                rows.append(
                    RequirementRow(
                        sequence_number=current_seq,
                        combined_text=combined,
                        section_number=section_match.group(1) if section_match else None,
                        first_row=current_first_row,
                        last_row=current_last_row,
                        sheet_name=sheet_name,
                    )
                )

        for row in ws.iter_rows(min_row=2, max_col=2):
            seq_cell, text_cell = row[0], row[1]
            text = str(text_cell.value).strip() if text_cell.value is not None else ""
            if not text and seq_cell.value is None:
                continue
            if seq_cell.value is not None:
                flush()
                current_seq = int(seq_cell.value)
                current_texts = [text]
                current_first_row = seq_cell.row
                current_last_row = seq_cell.row
            else:
                current_texts.append(text)
                current_last_row = text_cell.row
        flush()
        return rows
    finally:
        wb.close()
