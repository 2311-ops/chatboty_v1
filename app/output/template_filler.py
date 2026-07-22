"""Fills the canonical Ethiopia compliance-template workbook.

Only columns C (Compliance) and D (Comments) are ever written when the
extracted requirements came from this same template (the common case, since
the template's Column B is already human-curated to match the customer
tender). For a genuinely different customer document, fresh rows are written
for A/B/C/D, copying the template's body-row style. The original template
file on disk is never modified - callers must pass a path to a fresh copy.
"""

import copy
import math
from pathlib import Path

import openpyxl
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from app.agent.schemas import RequirementAssessment
from app.compliance.extractor import CustomerRequirement
from app.output.filenames import escape_formula_injection

SHEET_NAME = "SYSTEM REQUIREMENTS"
AUDIT_SHEET_NAME = "_Evidence_Audit"

_HEADER_ROW = 1
_SNO_COL, _REQ_COL, _COMPLIANCE_COL, _COMMENT_COL = 1, 2, 3, 4
_ROW_HEIGHT_PER_LINE = 15.0
_MIN_ROW_HEIGHT = 20.0


def _estimate_lines(text: str, column_width: float | None) -> int:
    chars_per_line = max(10, int((column_width or 40) * 1.05))
    return max(1, math.ceil(len(text) / chars_per_line))


def _fill_in_place(
    ws: Worksheet,
    requirements: list[CustomerRequirement],
    assessments_by_id: dict[str, RequirementAssessment],
) -> int:
    """Reuse mode: requirements were extracted from this exact template, so
    column A/B are already correct - only write C/D."""
    existing_rows = parse_compliance_template_rows_from_ws(ws)
    existing_by_seq = {r["sequence_number"]: r for r in existing_rows}
    comment_width = ws.column_dimensions["D"].width if "D" in ws.column_dimensions else None
    max_row = _HEADER_ROW

    for req in requirements:
        assessment = assessments_by_id.get(req.requirement_id)
        if assessment is None:
            continue
        row_info = existing_by_seq.get(req.sequence_number)
        if row_info is None:
            continue
        row = row_info["first_row"]
        max_row = max(max_row, row_info["last_row"])

        status_cell = ws.cell(row=row, column=_COMPLIANCE_COL, value=assessment.final_status)
        status_cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        existing_font = status_cell.font
        status_cell.font = Font(
            name=existing_font.name,
            size=existing_font.size,
            bold=True,
            italic=existing_font.italic,
            color=existing_font.color,
        )

        comment_text = escape_formula_injection(assessment.customer_comment)
        comment_cell = ws.cell(row=row, column=_COMMENT_COL, value=comment_text)
        comment_cell.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)

        lines_needed = _estimate_lines(assessment.customer_comment, comment_width)
        new_height = max(_MIN_ROW_HEIGHT, lines_needed * _ROW_HEIGHT_PER_LINE)
        current = ws.row_dimensions[row].height or 0
        if new_height > current:
            ws.row_dimensions[row].height = new_height

    return max_row


def parse_compliance_template_rows_from_ws(ws: Worksheet) -> list[dict]:
    """Same grouping logic as xlsx_parser.parse_compliance_template_rows, but
    operating on an already-open worksheet (avoids re-reading the file)."""
    rows: list[dict] = []
    current_seq = None
    current_first = None
    current_last = None

    def flush():
        if current_seq is not None:
            rows.append(
                {
                    "sequence_number": current_seq,
                    "first_row": current_first,
                    "last_row": current_last,
                }
            )

    for row in ws.iter_rows(min_row=2, max_col=2):
        seq_cell, text_cell = row[0], row[1]
        if seq_cell.value is None and text_cell.value is None:
            continue
        if seq_cell.value is not None:
            flush()
            current_seq = int(seq_cell.value)
            current_first = seq_cell.row
            current_last = seq_cell.row
        else:
            current_last = text_cell.row
    flush()
    return rows


def _copy_style(source_cell, target_cell) -> None:
    target_cell.font = copy.copy(source_cell.font)
    target_cell.fill = copy.copy(source_cell.fill)
    target_cell.border = copy.copy(source_cell.border)
    target_cell.alignment = copy.copy(source_cell.alignment)
    target_cell.number_format = source_cell.number_format


def _fill_fresh(
    ws: Worksheet,
    requirements: list[CustomerRequirement],
    assessments_by_id: dict[str, RequirementAssessment],
) -> int:
    """Fresh mode: requirements came from a different customer document -
    clear existing body rows and write one row per requirement, copying the
    style of the template's first body row (row 2)."""
    style_row = 2
    style_cells = [ws.cell(row=style_row, column=c) for c in range(1, 5)]

    # Clear existing body content (keep header row 1 untouched).
    for row in ws.iter_rows(min_row=2, max_row=ws.max_row, max_col=4):
        for cell in row:
            cell.value = None

    comment_width = ws.column_dimensions["D"].width if "D" in ws.column_dimensions else None
    req_width = ws.column_dimensions["B"].width if "B" in ws.column_dimensions else None

    row_index = 2
    for req in requirements:
        assessment = assessments_by_id.get(req.requirement_id)
        if assessment is None:
            continue
        for col, style_cell in zip(range(1, 5), style_cells, strict=True):
            target = ws.cell(row=row_index, column=col)
            _copy_style(style_cell, target)

        ws.cell(row=row_index, column=_SNO_COL, value=req.sequence_number)
        ws.cell(row=row_index, column=_REQ_COL, value=escape_formula_injection(req.original_text))
        status_cell = ws.cell(row=row_index, column=_COMPLIANCE_COL, value=assessment.final_status)
        status_cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        existing_font = status_cell.font
        status_cell.font = Font(
            name=existing_font.name,
            size=existing_font.size,
            bold=True,
            italic=existing_font.italic,
            color=existing_font.color,
        )
        comment_cell = ws.cell(
            row=row_index,
            column=_COMMENT_COL,
            value=escape_formula_injection(assessment.customer_comment),
        )
        comment_cell.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)

        req_lines = _estimate_lines(req.original_text, req_width)
        comment_lines = _estimate_lines(assessment.customer_comment, comment_width)
        ws.row_dimensions[row_index].height = max(
            _MIN_ROW_HEIGHT, max(req_lines, comment_lines) * _ROW_HEIGHT_PER_LINE
        )
        row_index += 1

    return row_index - 1


def _configure_print_setup(
    ws: Worksheet, last_row: int, paper_size: str, orientation: str, fit_to_width: int
) -> None:
    ws.print_area = f"A1:D{last_row}"
    ws.print_title_rows = "1:1"
    ws.page_setup.orientation = orientation
    ws.page_setup.fitToWidth = fit_to_width
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    paper_map = {"A4": 9, "LETTER": 1, "A3": 8}
    ws.page_setup.paperSize = str(paper_map.get(paper_size.upper(), 9))
    ws.page_margins.left = 0.3
    ws.page_margins.right = 0.3
    ws.page_margins.top = 0.4
    ws.page_margins.bottom = 0.4
    ws.page_margins.header = 0.2
    ws.page_margins.footer = 0.2


def _write_audit_sheet(
    wb, requirements: list[CustomerRequirement], assessments_by_id: dict[str, RequirementAssessment]
) -> None:
    if AUDIT_SHEET_NAME in wb.sheetnames:
        del wb[AUDIT_SHEET_NAME]
    audit_ws = wb.create_sheet(AUDIT_SHEET_NAME)
    headers = [
        "Requirement ID",
        "Final Status",
        "Atomic Claim",
        "Source File",
        "Page",
        "Section",
        "Evidence Excerpt",
        "Confidence",
        "Decision Rationale",
        "Prompt Version",
        "Knowledge Manifest Version",
    ]
    audit_ws.append(headers)

    for req in requirements:
        assessment = assessments_by_id.get(req.requirement_id)
        if assessment is None:
            continue
        for atomic in assessment.atomic_assessments:
            if atomic.evidence:
                for ev in atomic.evidence:
                    audit_ws.append(
                        [
                            assessment.requirement_id,
                            assessment.final_status,
                            atomic.rationale[:200],
                            ev.source_file,
                            ev.page_number,
                            ev.section,
                            ev.excerpt,
                            atomic.confidence,
                            atomic.rationale,
                            assessment.prompt_version,
                            assessment.knowledge_manifest_version,
                        ]
                    )
            else:
                audit_ws.append(
                    [
                        assessment.requirement_id,
                        assessment.final_status,
                        atomic.rationale[:200],
                        None,
                        None,
                        None,
                        "no evidence found",
                        atomic.confidence,
                        atomic.rationale,
                        assessment.prompt_version,
                        assessment.knowledge_manifest_version,
                    ]
                )

    for col_index in range(1, len(headers) + 1):
        audit_ws.column_dimensions[get_column_letter(col_index)].width = 20
    audit_ws.sheet_state = "hidden"


def fill_compliance_template(
    template_path: Path,
    requirements: list[CustomerRequirement],
    assessments: list[RequirementAssessment],
    output_path: Path,
    *,
    paper_size: str = "A4",
    orientation: str = "landscape",
    fit_to_width: int = 1,
) -> None:
    assessments_by_id = {a.requirement_id: a for a in assessments}
    wb = openpyxl.load_workbook(template_path)
    if SHEET_NAME not in wb.sheetnames:
        raise ValueError(f"Template is missing the required '{SHEET_NAME}' worksheet")
    ws = wb[SHEET_NAME]

    reuse_mode = bool(requirements) and all(r.source_sheet == SHEET_NAME for r in requirements)
    if reuse_mode:
        last_row = _fill_in_place(ws, requirements, assessments_by_id)
    else:
        last_row = _fill_fresh(ws, requirements, assessments_by_id)

    _configure_print_setup(ws, last_row, paper_size, orientation, fit_to_width)
    _write_audit_sheet(wb, requirements, assessments_by_id)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(output_path)
