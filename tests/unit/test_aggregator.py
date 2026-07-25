"""Unit tests for deterministic status aggregation and comment helpers."""

from unittest.mock import MagicMock

from app.agent.schemas import AtomicAssessment, AtomicClaim, CustomerRequirement
from app.compliance.aggregator import (
    aggregate_confidence,
    aggregate_status,
    build_requirement_assessment,
    collect_evidence,
    synthesize_comment,
)


def _claim(claim_id: str, mandatory: bool = True) -> AtomicClaim:
    return AtomicClaim(claim_id=claim_id, claim_text=f"claim {claim_id}", mandatory=mandatory)


def _assessment(claim_id: str, status: str, confidence: float = 0.8, evidence=None) -> AtomicAssessment:
    return AtomicAssessment(
        claim_id=claim_id,
        status=status,
        rationale="r",
        confidence=confidence,
        evidence=evidence or [],
    )


class TestAggregateStatus:
    def test_all_yes_is_yes(self):
        claims = [_claim("a"), _claim("b")]
        assessments = [_assessment("a", "YES"), _assessment("b", "YES")]
        assert aggregate_status(assessments, claims) == "YES"

    def test_all_no_is_no(self):
        claims = [_claim("a"), _claim("b")]
        assessments = [_assessment("a", "NO"), _assessment("b", "NO")]
        assert aggregate_status(assessments, claims) == "NO"

    def test_mixed_is_partially(self):
        claims = [_claim("a"), _claim("b"), _claim("c")]
        assessments = [
            _assessment("a", "YES"),
            _assessment("b", "NO"),
            _assessment("c", "PARTIALLY"),
        ]
        assert aggregate_status(assessments, claims) == "PARTIALLY"

    def test_one_yes_one_no_is_partially(self):
        claims = [_claim("a"), _claim("b")]
        assessments = [_assessment("a", "YES"), _assessment("b", "NO")]
        assert aggregate_status(assessments, claims) == "PARTIALLY"

    def test_optional_claim_excluded_from_aggregation(self):
        claims = [_claim("a", mandatory=True), _claim("b", mandatory=False)]
        assessments = [_assessment("a", "YES"), _assessment("b", "NO")]
        # Only the mandatory claim should drive the aggregate.
        assert aggregate_status(assessments, claims) == "YES"


class TestCollectEvidence:
    def test_dedupes_identical_evidence(self, sample_evidence):
        assessments = [
            _assessment("a", "YES", evidence=[sample_evidence]),
            _assessment("b", "YES", evidence=[sample_evidence]),
        ]
        evidence = collect_evidence(assessments)
        assert len(evidence) == 1


class TestAggregateConfidence:
    def test_uses_minimum_confidence(self):
        assessments = [
            _assessment("a", "YES", confidence=0.9),
            _assessment("b", "YES", confidence=0.3),
        ]
        assert aggregate_confidence(assessments) == 0.3

    def test_empty_list_is_zero(self):
        assert aggregate_confidence([]) == 0.0


class TestSynthesizeComment:
    def test_llm_can_be_disabled_for_deterministic_comment(self, sample_evidence):
        llm = MagicMock()
        requirement = CustomerRequirement(
            requirement_id="r1",
            sequence_number=1,
            original_text="Provide outage notifications.",
            normalized_text="Provide outage notifications.",
            source_file="rfp.pdf",
        )
        assessment = _assessment("a", "YES", evidence=[sample_evidence])
        assessment.supported_capability = "Outage notification"

        comment = synthesize_comment(llm, requirement, "YES", [assessment], use_llm=False)

        assert "Outage notification" in comment
        assert "Evidence:" in comment
        llm.with_structured_output.assert_not_called()


class TestBuildRequirementAssessment:
    def test_propagates_requirement_category(self):
        requirement = CustomerRequirement(
            requirement_id="r1",
            sequence_number=1,
            original_text="Shall comply with IEC 62053.",
            normalized_text="Shall comply with IEC 62053.",
            source_file="rfp.pdf",
            requirement_category="certification",
        )
        assessment = build_requirement_assessment(
            requirement,
            [_assessment("a", "NO")],
            comment="This capability is not documented in the currently approved Symbiot sources.",
            prompt_version="v1",
            knowledge_manifest_version="m1",
        )
        assert assessment.requirement_category == "certification"

    def test_appends_out_of_scope_note_for_non_yes_hardware_certification(self):
        requirement = CustomerRequirement(
            requirement_id="r1",
            sequence_number=1,
            original_text="Casing shall be flame retardant nylon.",
            normalized_text="Casing shall be flame retardant nylon.",
            source_file="rfp.pdf",
            requirement_category="hardware",
        )
        base_comment = "This capability is not documented in the currently approved Symbiot sources."
        assessment = build_requirement_assessment(
            requirement,
            [_assessment("a", "NO")],
            comment=base_comment,
            prompt_version="v1",
            knowledge_manifest_version="m1",
        )
        assert assessment.customer_comment.startswith(base_comment)
        assert "outside the scope of a software platform" in assessment.customer_comment

    def test_no_note_appended_for_software_category(self):
        requirement = CustomerRequirement(
            requirement_id="r1",
            sequence_number=1,
            original_text="Provide role-based access control.",
            normalized_text="Provide role-based access control.",
            source_file="rfp.pdf",
            requirement_category="software",
        )
        base_comment = "This capability is not documented in the currently approved Symbiot sources."
        assessment = build_requirement_assessment(
            requirement,
            [_assessment("a", "NO")],
            comment=base_comment,
            prompt_version="v1",
            knowledge_manifest_version="m1",
        )
        assert assessment.customer_comment == base_comment

    def test_no_note_appended_when_status_is_yes(self):
        requirement = CustomerRequirement(
            requirement_id="r1",
            sequence_number=1,
            original_text="Shall comply with IEC 62053.",
            normalized_text="Shall comply with IEC 62053.",
            source_file="rfp.pdf",
            requirement_category="certification",
        )
        base_comment = "Symbiot supports this requirement based on the evidence reviewed."
        assessment = build_requirement_assessment(
            requirement,
            [_assessment("a", "YES")],
            comment=base_comment,
            prompt_version="v1",
            knowledge_manifest_version="m1",
        )
        assert assessment.customer_comment == base_comment
