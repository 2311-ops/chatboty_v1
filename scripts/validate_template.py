#!/usr/bin/env python
"""CLI: sanity-check the canonical Ethiopia compliance template's structure.

Usage: uv run python scripts/validate_template.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import get_settings  # noqa: E402
from app.ingestion.xlsx_parser import parse_compliance_template_rows  # noqa: E402
from app.output.template_filler import SHEET_NAME  # noqa: E402


def main() -> int:
    settings = get_settings()
    template_path = settings.template_path
    if not template_path.is_file():
        print(f"TEMPLATE NOT FOUND: {template_path}")
        return 1

    import openpyxl

    wb = openpyxl.load_workbook(template_path, data_only=True)
    if SHEET_NAME not in wb.sheetnames:
        print(f"MISSING REQUIRED SHEET: {SHEET_NAME}. Found: {wb.sheetnames}")
        return 1
    ws = wb[SHEET_NAME]
    header = [ws.cell(row=1, column=c).value for c in range(1, 5)]
    print(f"Sheet: {SHEET_NAME}  dims={ws.dimensions}")
    print(f"Header row: {header}")

    rows = parse_compliance_template_rows(str(template_path))
    print(f"Requirement groups detected: {len(rows)}")
    for r in rows[:5]:
        print(f"  #{r.sequence_number} [{r.section_number}] {r.combined_text[:80]!r}")

    ok = header == ["S/No.", "SYSTEM REQUIREMENTS", "Compliance", "Comments"] and len(rows) > 0
    print("VALID" if ok else "INVALID")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
