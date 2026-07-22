"""Unit tests for the deterministic (non-LLM) validation gate."""

from app.agent.schemas import CustomerRequirement, RequirementAssessment, TrustNamespace
from app.compliance.validator import validate_assessment


def _requirement(text: str = "The system shall do X.") -> CustomerRequirement:
    return CustomerRequirement(
        requirement_id="r1",
        sequence_number=1,
        original_text=text,
        normalized_text=text,
        source_file="rfp.pdf",
    )


def _assessment(status: str, comment: str = "A comment.", evidence=None, original_text="The system shall do X."):
    return RequirementAssessment(
        requirement_id="r1",
        original_text=original_text,
        final_status=status,
        customer_comment=comment,
        evidence=evidence or [],
    )


class TestValidateAssessment:
    def test_forces_no_on_unsupported_yes(self):
        assessment = _assessment("YES", evidence=[])
        result = validate_assessment(assessment, _requirement(), {})
        assert result.final_status == "NO"
        assert any(f.code == "validation_failed" for f in result.reviewer_flags)

    def test_forces_no_on_missing_comment(self):
        assessment = _assessment("PARTIALLY", comment="   ")
        result = validate_assessment(assessment, _requirement(), {})
        assert result.final_status == "NO"

    def test_forces_no_on_original_text_mismatch(self):
        assessment = _assessment("PARTIALLY", original_text="Different text entirely.")
        result = validate_assessment(assessment, _requirement(), {})
        assert result.final_status == "NO"

    def test_forces_no_on_invented_page_reference(self, sample_evidence):
        bad_evidence = sample_evidence.model_copy(update={"page_number": 9999})
        assessment = _assessment("PARTIALLY", evidence=[bad_evidence])
        result = validate_assessment(assessment, _requirement(), {"Symbiot_Reporter.pdf": 50})
        assert result.final_status == "NO"
        assert any("invented_page_reference" in f.message for f in result.reviewer_flags)

    def test_forces_no_on_namespace_leakage(self, sample_evidence):
        leaked = sample_evidence.model_copy(update={"trust_namespace": TrustNamespace.CUSTOMER_JOB_DOCUMENTS})
        assessment = _assessment("PARTIALLY", evidence=[leaked])
        result = validate_assessment(assessment, _requirement(), {})
        assert result.final_status == "NO"
        assert not result.evidence  # leaked evidence is stripped

    def test_valid_assessment_passes_through_unchanged(self, sample_evidence):
        assessment = _assessment("PARTIALLY", evidence=[sample_evidence])
        result = validate_assessment(assessment, _requirement(), {"Symbiot_Reporter.pdf": 100})
        assert result.final_status == "PARTIALLY"
        assert result.evidence == [sample_evidence]
