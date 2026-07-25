"""Unit tests for template_filler helpers. Confidence-flagging tests are pure
functions, no workbook needed. The drift-detection tests build a minimal
in-memory workbook (see tests/golden for full-workbook coverage against the
real template)."""

import openpyxl

from app.agent.schemas import CustomerRequirement, RequirementAssessment
from app.output.template_filler import (
    _comment_with_confidence_flag,
    _fill_in_place,
    _needs_confidence_flag,
    parse_compliance_template_rows_from_ws,
)


def _assessment(confidence: float) -> RequirementAssessment:
    return RequirementAssessment(
        requirement_id="r1",
        original_text="A requirement.",
        final_status="PARTIALLY",
        customer_comment="Some comment.",
        confidence=confidence,
    )


class TestNeedsConfidenceFlag:
    def test_zero_confidence_is_not_flagged(self):
        # 0.0 almost always means "no evidence found at all", already obvious
        # from the comment text - flagging it adds no new signal.
        assert _needs_confidence_flag(0.0) is False

    def test_full_confidence_is_not_flagged(self):
        assert _needs_confidence_flag(1.0) is False

    def test_middle_confidence_is_flagged(self):
        assert _needs_confidence_flag(0.5) is True
        assert _needs_confidence_flag(0.8) is True


class TestCommentWithConfidenceFlag:
    def test_appends_suffix_for_low_confidence(self):
        assessment = _assessment(0.5)
        result = _comment_with_confidence_flag("Base comment.", assessment)
        assert result.startswith("Base comment.")
        assert "50%" in result
        assert "manual verification" in result

    def test_leaves_comment_unchanged_for_full_confidence(self):
        assessment = _assessment(1.0)
        result = _comment_with_confidence_flag("Base comment.", assessment)
        assert result == "Base comment."

    def test_leaves_comment_unchanged_for_zero_confidence(self):
        assessment = _assessment(0.0)
        result = _comment_with_confidence_flag("Base comment.", assessment)
        assert result == "Base comment."


def _requirement(seq: int, text: str) -> CustomerRequirement:
    return CustomerRequirement(
        requirement_id=f"r{seq}",
        sequence_number=seq,
        original_text=text,
        normalized_text=text,
        source_file="rfp.pdf",
        source_sheet="SYSTEM REQUIREMENTS",
    )


def _requirement_assessment(req_id: str, status: str = "YES") -> RequirementAssessment:
    return RequirementAssessment(
        requirement_id=req_id,
        original_text="",
        final_status=status,
        customer_comment="A comment.",
        confidence=1.0,
    )


def _build_ws(rows: list[tuple[int, str]]):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "SYSTEM REQUIREMENTS"
    ws.append(["S/No.", "SYSTEM REQUIREMENTS", "Compliance", "Comments"])
    for seq, text in rows:
        ws.append([seq, text, None, None])
    return ws


class TestParseComplianceTemplateRowsFromWs:
    def test_captures_text_for_single_row_group(self):
        ws = _build_ws([(1, "First requirement text.")])
        rows = parse_compliance_template_rows_from_ws(ws)
        assert rows == [{"sequence_number": 1, "first_row": 2, "last_row": 2, "text": "First requirement text."}]

    def test_joins_continuation_rows_into_one_text(self):
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(["S/No.", "SYSTEM REQUIREMENTS", "Compliance", "Comments"])
        ws.append([1, "Opening line.", None, None])
        ws.append([None, "Continuation line.", None, None])
        rows = parse_compliance_template_rows_from_ws(ws)
        assert rows[0]["text"] == "Opening line. Continuation line."
        assert rows[0]["first_row"] == 2
        assert rows[0]["last_row"] == 3


class TestFillInPlaceDriftDetection:
    def test_matching_text_leaves_column_b_untouched(self):
        """The common, correct case: the on-disk template's row text still
        matches what was extracted and judged - column B is left as-is."""
        ws = _build_ws([(1, "The system shall support MFA.")])
        req = _requirement(1, "The system shall support MFA.")
        assessment = _requirement_assessment(req.requirement_id)

        _fill_in_place(ws, [req], {req.requirement_id: assessment})

        assert ws.cell(row=2, column=2).value == "The system shall support MFA."
        assert ws.cell(row=2, column=3).value == "YES"

    def test_drifted_text_is_rewritten_from_the_extracted_requirement(self):
        """Reproduces the real bug found in production testing: the on-disk
        canonical template had been edited after a requirement at the same
        S/No was extracted and classified from a different uploaded document,
        so the displayed requirement text no longer matched what was judged.
        The fix rewrites column B from the extracted text instead of
        silently showing the stale, unrelated on-disk text."""
        ws = _build_ws([(19, "2.6. Existing Infrastructure Utilization: reuse current transformers.")])
        req = _requirement(19, "3 X 400V Reference frequency 50Hz Consumption <0.5VA.")
        assessment = _requirement_assessment(req.requirement_id, status="PARTIALLY")

        _fill_in_place(ws, [req], {req.requirement_id: assessment})

        assert ws.cell(row=2, column=2).value == "3 X 400V Reference frequency 50Hz Consumption <0.5VA."
        assert ws.cell(row=2, column=3).value == "PARTIALLY"

    def test_whitespace_only_differences_do_not_trigger_a_rewrite(self):
        """Multi-line source formatting (extra spaces/newlines from PDF
        extraction) should not be treated as real drift."""
        ws = _build_ws([(1, "The   system  shall\nsupport MFA.")])
        req = _requirement(1, "The system shall support MFA.")
        assessment = _requirement_assessment(req.requirement_id)

        _fill_in_place(ws, [req], {req.requirement_id: assessment})

        # Original on-disk formatting is preserved, not overwritten, since
        # the normalized content actually matches.
        assert ws.cell(row=2, column=2).value == "The   system  shall\nsupport MFA."
