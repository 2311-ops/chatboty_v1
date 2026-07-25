"""Unit tests for atomic claim classification - the LLM is always mocked."""

from unittest.mock import MagicMock

from app.agent.schemas import AtomicClaim, ClaimClassification
from app.compliance.classifier import classify_claim


def _claim() -> AtomicClaim:
    return AtomicClaim(claim_id="c1", claim_text="Support MFA", mandatory=True)


def _mock_llm(classification: ClaimClassification) -> MagicMock:
    llm = MagicMock()
    structured = MagicMock()
    structured.invoke.return_value = classification
    llm.with_structured_output.return_value = structured
    return llm


def _classification(**overrides) -> ClaimClassification:
    data = {
        "status": "NO",
        "rationale": "Unsupported.",
        "supported_capability": None,
        "missing_elements": [],
        "implementation_conditions": [],
        "alternative_solution": None,
        "evidence_indexes": [],
        "confidence": 0.5,
    }
    data.update(overrides)
    return ClaimClassification(**data)


class TestClassifyClaim:
    def test_no_evidence_short_circuits_to_no_without_calling_llm(self):
        llm = MagicMock()
        result = classify_claim(llm, _claim(), evidence=[])
        assert result.status == "NO"
        llm.with_structured_output.assert_not_called()

    def test_yes_with_cited_evidence_is_kept(self, sample_evidence):
        classification = _classification(
            status="YES", rationale="Supported.", evidence_indexes=[0], confidence=0.9
        )
        llm = _mock_llm(classification)
        result = classify_claim(llm, _claim(), evidence=[sample_evidence])
        assert result.status == "YES"
        assert result.evidence == [sample_evidence]

    def test_yes_without_cited_evidence_is_downgraded_to_partially(self, sample_evidence):
        classification = _classification(
            status="YES", rationale="Supported.", evidence_indexes=[], confidence=0.9
        )
        llm = _mock_llm(classification)
        result = classify_claim(llm, _claim(), evidence=[sample_evidence], require_evidence_for_yes=True)
        assert result.status == "PARTIALLY"

    def test_model_failure_falls_back_to_conservative_no(self, sample_evidence):
        llm = MagicMock()
        structured = MagicMock()
        structured.invoke.side_effect = RuntimeError("API error")
        llm.with_structured_output.return_value = structured

        result = classify_claim(llm, _claim(), evidence=[sample_evidence])
        assert result.status == "NO"
        assert result.confidence == 0.0
        # A non-malformed-output failure (network error, auth error, etc.)
        # should not trigger the temperature-nudge retry - it's a different
        # failure class and retrying identically is unlikely to help.
        llm.model_copy.assert_not_called()

    def test_malformed_structured_output_retries_once_and_recovers(self, sample_evidence):
        llm = MagicMock()
        structured = MagicMock()
        structured.invoke.side_effect = Exception(
            "Error code: 400 - {'error': {'code': 'tool_use_failed', "
            "'message': 'Failed to call a function. Please adjust your prompt.'}}"
        )
        llm.with_structured_output.return_value = structured

        retry_classification = _classification(
            status="YES", rationale="Recovered.", evidence_indexes=[0], confidence=0.7
        )
        nudged_llm = MagicMock()
        nudged_structured = MagicMock()
        nudged_structured.invoke.return_value = retry_classification
        nudged_llm.with_structured_output.return_value = nudged_structured
        llm.model_copy.return_value = nudged_llm

        result = classify_claim(llm, _claim(), evidence=[sample_evidence])

        assert result.status == "YES"
        llm.model_copy.assert_called_once()
        nudged_structured.invoke.assert_called_once()

    def test_malformed_structured_output_retry_failure_falls_back_to_conservative_no(self, sample_evidence):
        llm = MagicMock()
        structured = MagicMock()
        structured.invoke.side_effect = Exception("tool_use_failed: repeated field")
        llm.with_structured_output.return_value = structured

        nudged_llm = MagicMock()
        nudged_structured = MagicMock()
        nudged_structured.invoke.side_effect = Exception("tool_use_failed again")
        nudged_llm.with_structured_output.return_value = nudged_structured
        llm.model_copy.return_value = nudged_llm

        result = classify_claim(llm, _claim(), evidence=[sample_evidence])

        assert result.status == "NO"
        assert result.confidence == 0.0

    def test_evidence_indexes_out_of_range_are_ignored(self, sample_evidence):
        classification = _classification(
            status="PARTIALLY", rationale="Partial.", evidence_indexes=[5, -1], confidence=0.5
        )
        llm = _mock_llm(classification)
        result = classify_claim(llm, _claim(), evidence=[sample_evidence])
        assert result.evidence == []

    def test_string_and_null_list_fields_are_normalized(self, sample_evidence):
        classification = _classification(
            status="NO",
            rationale="Unsupported.",
            missing_elements="Missing certificate",
            implementation_conditions=None,
            evidence_indexes=[],
            confidence=0.4,
        )
        llm = _mock_llm(classification)

        result = classify_claim(llm, _claim(), evidence=[sample_evidence])

        assert result.missing_elements == ["Missing certificate"]
        assert result.implementation_conditions == []

    def test_low_self_reported_confidence_is_raised_by_strong_cited_evidence(self, sample_evidence):
        # sample_evidence.relevance_score == 0.9, so the floor is 0.9 * 0.6 = 0.54,
        # which should pull a suspiciously-low self-reported 0.0 up to 0.54 - the
        # exact miscalibration pattern observed with Groq's llama-3.1-8b-instant.
        classification = _classification(
            status="NO", rationale="Not documented.", evidence_indexes=[0], confidence=0.0
        )
        llm = _mock_llm(classification)
        result = classify_claim(llm, _claim(), evidence=[sample_evidence])
        assert result.confidence == 0.9 * 0.6

    def test_high_self_reported_confidence_is_never_lowered_by_evidence_floor(self, sample_evidence):
        weak_evidence = sample_evidence.model_copy(update={"relevance_score": 0.1})
        classification = _classification(
            status="NO", rationale="Not documented.", evidence_indexes=[0], confidence=0.95
        )
        llm = _mock_llm(classification)
        result = classify_claim(llm, _claim(), evidence=[weak_evidence])
        assert result.confidence == 0.95

    def test_no_cited_evidence_keeps_low_self_reported_confidence_unfloored(self, sample_evidence):
        # The model answered normally (not a call failure) but chose not to cite
        # any evidence - the floor must stay 0 so this still reads as "needs
        # review" in the confidence-sorted queue, same as a genuine failure.
        classification = _classification(
            status="NO", rationale="Not documented.", evidence_indexes=[], confidence=0.05
        )
        llm = _mock_llm(classification)
        result = classify_claim(llm, _claim(), evidence=[sample_evidence])
        assert result.confidence == 0.05

    def test_stringified_evidence_indexes_are_normalized(self, sample_evidence):
        classification = _classification(
            status="YES",
            rationale="Supported.",
            missing_elements="None",
            implementation_conditions="Normal configuration",
            evidence_indexes="[0, 2, 4]",
            confidence=0.8,
        )
        llm = _mock_llm(classification)

        result = classify_claim(llm, _claim(), evidence=[sample_evidence], require_evidence_for_yes=True)

        assert result.status == "YES"
        assert result.evidence == [sample_evidence]
        assert result.missing_elements == []
        assert result.implementation_conditions == ["Normal configuration"]
