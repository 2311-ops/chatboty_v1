"""Golden tests for the Ethiopia compliance template filler, run against the
real canonical template (skipped if private_assets isn't present)."""

import openpyxl
import pytest

from app.agent.schemas import RequirementAssessment
from app.compliance.extractor import extract_from_xlsx
from app.config import get_settings
from app.ingestion.manifest import sha256_file
from app.output.template_filler import AUDIT_SHEET_NAME, SHEET_NAME, fill_compliance_template

_settings = get_settings()
_TEMPLATE_PATH = _settings.template_path
_requires_template = pytest.mark.skipif(
    not _TEMPLATE_PATH.is_file(), reason="private_assets/templates/Ethiopia tender.xlsx not present"
)


def _fixture_assessments(requirements) -> list[RequirementAssessment]:
    pattern = ["YES", "PARTIALLY", "NO"]
    out = []
    for i, req in enumerate(requirements):
        out.append(
            RequirementAssessment(
                requirement_id=req.requirement_id,
                original_text=req.original_text,
                final_status=pattern[i % 3],
                customer_comment=f"Fixture comment for requirement {i + 1}.",
                evidence=[],
            )
        )
    return out


@_requires_template
class TestFillComplianceTemplate:
    def test_original_template_is_never_modified(self, tmp_path):
        original_hash = sha256_file(_TEMPLATE_PATH)
        requirements, _coverage = extract_from_xlsx(str(_TEMPLATE_PATH), "Ethiopia tender.xlsx")
        assessments = _fixture_assessments(requirements)

        output_path = tmp_path / "output.xlsx"
        fill_compliance_template(_TEMPLATE_PATH, requirements, assessments, output_path)

        assert sha256_file(_TEMPLATE_PATH) == original_hash

    def test_preserves_all_original_sheets(self, tmp_path):
        requirements, _coverage = extract_from_xlsx(str(_TEMPLATE_PATH), "Ethiopia tender.xlsx")
        assessments = _fixture_assessments(requirements)
        output_path = tmp_path / "output.xlsx"
        fill_compliance_template(_TEMPLATE_PATH, requirements, assessments, output_path)

        original_sheets = set(openpyxl.load_workbook(_TEMPLATE_PATH).sheetnames)
        output_sheets = set(openpyxl.load_workbook(output_path).sheetnames)
        assert original_sheets.issubset(output_sheets)

    def test_four_column_headers_unchanged(self, tmp_path):
        requirements, _coverage = extract_from_xlsx(str(_TEMPLATE_PATH), "Ethiopia tender.xlsx")
        assessments = _fixture_assessments(requirements)
        output_path = tmp_path / "output.xlsx"
        fill_compliance_template(_TEMPLATE_PATH, requirements, assessments, output_path)

        ws = openpyxl.load_workbook(output_path, data_only=True)[SHEET_NAME]
        header = [ws.cell(row=1, column=c).value for c in range(1, 5)]
        assert header == ["S/No.", "SYSTEM REQUIREMENTS", "Compliance", "Comments"]

    def test_compliance_values_are_uppercase_and_valid(self, tmp_path):
        requirements, _coverage = extract_from_xlsx(str(_TEMPLATE_PATH), "Ethiopia tender.xlsx")
        assessments = _fixture_assessments(requirements)
        output_path = tmp_path / "output.xlsx"
        fill_compliance_template(_TEMPLATE_PATH, requirements, assessments, output_path)

        ws = openpyxl.load_workbook(output_path, data_only=True)[SHEET_NAME]
        seen_statuses = set()
        for row in ws.iter_rows(min_row=2, max_col=3):
            value = row[2].value
            if value is not None:
                seen_statuses.add(value)
        assert seen_statuses
        assert seen_statuses.issubset({"YES", "PARTIALLY", "NO"})
        assert all(s == s.upper() for s in seen_statuses)

    def test_every_requirement_row_has_a_comment(self, tmp_path):
        requirements, _coverage = extract_from_xlsx(str(_TEMPLATE_PATH), "Ethiopia tender.xlsx")
        assessments = _fixture_assessments(requirements)
        output_path = tmp_path / "output.xlsx"
        fill_compliance_template(_TEMPLATE_PATH, requirements, assessments, output_path)

        ws = openpyxl.load_workbook(output_path, data_only=True)[SHEET_NAME]
        assessments_by_seq = {r.sequence_number: a for r, a in zip(requirements, assessments, strict=True)}
        for _seq, _ in assessments_by_seq.items():
            pass  # sanity - just ensure the mapping was built without error
        comment_count = sum(
            1 for row in ws.iter_rows(min_row=2, max_col=4) if row[0].value is not None and row[3].value
        )
        assert comment_count == len(requirements)

    def test_hidden_audit_sheet_stays_hidden(self, tmp_path):
        requirements, _coverage = extract_from_xlsx(str(_TEMPLATE_PATH), "Ethiopia tender.xlsx")
        assessments = _fixture_assessments(requirements)
        output_path = tmp_path / "output.xlsx"
        fill_compliance_template(_TEMPLATE_PATH, requirements, assessments, output_path)

        wb = openpyxl.load_workbook(output_path)
        assert AUDIT_SHEET_NAME in wb.sheetnames
        assert wb[AUDIT_SHEET_NAME].sheet_state == "hidden"

    def test_print_area_and_repeating_header(self, tmp_path):
        requirements, _coverage = extract_from_xlsx(str(_TEMPLATE_PATH), "Ethiopia tender.xlsx")
        assessments = _fixture_assessments(requirements)
        output_path = tmp_path / "output.xlsx"
        fill_compliance_template(_TEMPLATE_PATH, requirements, assessments, output_path)

        ws = openpyxl.load_workbook(output_path)[SHEET_NAME]
        assert ws.print_area is not None
        assert "$A$1" in ws.print_area
        assert ws.print_area.split("!")[1].split(":")[1].startswith("$D$")
        assert ws.print_title_rows == "$1:$1"
        assert ws.page_setup.orientation == "landscape"
        assert ws.page_setup.fitToWidth == 1

    def test_formula_injection_is_escaped_in_comments(self, tmp_path):
        requirements, _coverage = extract_from_xlsx(str(_TEMPLATE_PATH), "Ethiopia tender.xlsx")
        assessments = _fixture_assessments(requirements)
        assessments[0].customer_comment = "=cmd|'/c calc'!A1"
        assessments[0].confidence = 1.0  # avoid the confidence-flag suffix, out of scope for this test
        output_path = tmp_path / "output.xlsx"
        fill_compliance_template(_TEMPLATE_PATH, requirements, assessments, output_path)

        ws = openpyxl.load_workbook(output_path, data_only=True)[SHEET_NAME]
        first_row = requirements[0]
        # Find the row this requirement was written to and confirm the leading '=' was neutralized.
        found = False
        for row in ws.iter_rows(min_row=2, max_col=4):
            if row[3].value and str(row[3].value).endswith("calc'!A1"):
                assert not str(row[3].value).startswith("=")
                found = True
        assert found
        _ = first_row
