"""Unit tests for compound-requirement decomposition into atomic claims."""

from unittest.mock import MagicMock

from app.agent.schemas import CustomerRequirement
from app.compliance.decomposer import decompose_requirement


def _requirement(text: str) -> CustomerRequirement:
    return CustomerRequirement(
        requirement_id="r1",
        sequence_number=1,
        original_text=text,
        normalized_text=text,
        source_file="rfp.pdf",
    )


class TestDecomposeRequirement:
    def test_compound_requirement_splits_into_multiple_claims(self):
        from app.compliance.decomposer import _AtomicClaimDraft, _DecomposedClaims

        llm = MagicMock()
        structured = MagicMock()
        structured.invoke.return_value = _DecomposedClaims(
            claims=[
                _AtomicClaimDraft(claim_text="MFA", mandatory=True),
                _AtomicClaimDraft(claim_text="RBAC", mandatory=True),
                _AtomicClaimDraft(claim_text="AES-256 encryption at rest", mandatory=True),
                _AtomicClaimDraft(claim_text="TLS 1.2 in transit", mandatory=True),
                _AtomicClaimDraft(claim_text="secure audit logging", mandatory=True),
            ]
        )
        llm.with_structured_output.return_value = structured

        claims = decompose_requirement(
            llm,
            _requirement(
                "The system shall provide MFA, RBAC, AES-256 encryption at rest, TLS 1.2 in "
                "transit, and secure audit logging."
            ),
        )
        assert len(claims) == 5
        assert {c.claim_text for c in claims} == {
            "MFA",
            "RBAC",
            "AES-256 encryption at rest",
            "TLS 1.2 in transit",
            "secure audit logging",
        }

    def test_atomic_requirement_returns_single_claim(self):
        from app.compliance.decomposer import _AtomicClaimDraft, _DecomposedClaims

        llm = MagicMock()
        structured = MagicMock()
        structured.invoke.return_value = _DecomposedClaims(
            claims=[_AtomicClaimDraft(claim_text="Provide real-time monitoring", mandatory=True)]
        )
        llm.with_structured_output.return_value = structured

        claims = decompose_requirement(llm, _requirement("The system shall provide real-time monitoring."))
        assert len(claims) == 1

    def test_model_failure_falls_back_to_single_atomic_claim(self):
        llm = MagicMock()
        structured = MagicMock()
        structured.invoke.side_effect = RuntimeError("boom")
        llm.with_structured_output.return_value = structured

        requirement = _requirement("The system shall do something.")
        claims = decompose_requirement(llm, requirement)
        assert len(claims) == 1
        assert claims[0].claim_text == requirement.normalized_text

    def test_empty_claims_response_falls_back_to_single_claim(self):
        from app.compliance.decomposer import _DecomposedClaims

        llm = MagicMock()
        structured = MagicMock()
        structured.invoke.return_value = _DecomposedClaims(claims=[])
        llm.with_structured_output.return_value = structured

        requirement = _requirement("The system shall do something.")
        claims = decompose_requirement(llm, requirement)
        assert len(claims) == 1

    def test_llm_can_be_disabled_for_single_claim_fast_path(self):
        llm = MagicMock()
        requirement = _requirement("The system shall do something.")

        claims = decompose_requirement(llm, requirement, use_llm=False)

        assert len(claims) == 1
        assert claims[0].claim_text == requirement.normalized_text
        llm.with_structured_output.assert_not_called()
