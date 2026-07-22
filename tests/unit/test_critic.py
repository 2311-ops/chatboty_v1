"""Unit tests for the deterministic compliance critic."""

from app.agent.critic import review_assessment
from app.agent.schemas import AtomicAssessment, RequirementAssessment


def _base_assessment(final_status: str, original_text: str = "The system shall do X.") -> RequirementAssessment:
    return RequirementAssessment(
        requirement_id="r1",
        original_text=original_text,
        final_status=final_status,
        customer_comment="Some comment.",
        atomic_assessments=[AtomicAssessment(claim_id="c1", status=final_status, rationale="rationale text")],
        evidence=[],
        confidence=0.5,
    )


class TestReviewAssessment:
    def test_downgrades_yes_without_evidence(self):
        assessment = _base_assessment("YES")
        result = review_assessment(assessment)
        assert result.final_status == "PARTIALLY"
        assert any(f.code == "yes_without_evidence" for f in result.reviewer_flags)

    def test_yes_with_evidence_is_untouched(self, sample_evidence):
        assessment = _base_assessment("YES")
        assessment.evidence = [sample_evidence]
        result = review_assessment(assessment)
        assert result.final_status == "YES"

    def test_flags_partially_without_gap_statement(self):
        assessment = _base_assessment("PARTIALLY")
        assessment.atomic_assessments[0].missing_elements = []
        assessment.atomic_assessments[0].implementation_conditions = []
        result = review_assessment(assessment)
        assert any(f.code == "partial_missing_gap_statement" for f in result.reviewer_flags)

    def test_downgrades_standards_overclaim_without_certification_evidence(self, sample_evidence):
        assessment = _base_assessment(
            "YES",
            original_text="The system shall comply with IEC 62053 certification requirements.",
        )
        # Evidence present but doesn't mention certification-type language.
        assessment.evidence = [sample_evidence]
        result = review_assessment(assessment)
        assert result.final_status == "PARTIALLY"
        assert any(f.code == "standards_overclaim_risk" for f in result.reviewer_flags)
