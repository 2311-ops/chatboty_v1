"""Deterministic, non-LLM validation gate. Runs after the critic and can only
force a requirement to a safe NO - it never fabricates a more favorable status.
"""

import logging

from app.agent.schemas import (
    ComplianceStatus,
    CustomerRequirement,
    RequirementAssessment,
    ReviewerFlag,
    TrustNamespace,
)

logger = logging.getLogger(__name__)

_VALID_STATUSES = set(ComplianceStatus.__args__)  # {"YES", "PARTIALLY", "NO"}

_SAFE_FALLBACK_COMMENT = (
    "NO — Not documented in the supplied approved sources. "
    "(This response was substituted by an automated validation safeguard; "
    "see reviewer_flags for the reason.)"
)

_ALLOWED_EVIDENCE_NAMESPACES = {
    TrustNamespace.TRUSTED_PRODUCT_KNOWLEDGE,
    TrustNamespace.APPROVED_COMPANY_COMMITMENTS,
    TrustNamespace.PRIOR_ASSESSMENT_EXAMPLES,
    # Allowed as cited evidence (not a namespace-leakage violation), but never
    # sufficient alone for YES - that's enforced in classify_claim(), not here.
    TrustNamespace.COMPANY_BACKGROUND,
}


def validate_assessment(
    assessment: RequirementAssessment,
    requirement: CustomerRequirement,
    known_page_counts: dict[str, int],
) -> RequirementAssessment:
    violations: list[str] = []

    if assessment.final_status not in _VALID_STATUSES:
        violations.append(f"invalid_status:{assessment.final_status}")

    if not assessment.customer_comment or not assessment.customer_comment.strip():
        violations.append("missing_comment")

    if assessment.final_status == "YES" and not assessment.evidence:
        violations.append("unsupported_yes")

    if assessment.original_text != requirement.original_text:
        violations.append("original_text_mismatch")

    for ev in assessment.evidence:
        if ev.trust_namespace not in _ALLOWED_EVIDENCE_NAMESPACES:
            violations.append(f"namespace_leakage:{ev.trust_namespace}")
        if ev.page_number is not None:
            known_pages = known_page_counts.get(ev.source_file)
            if known_pages is not None and not (1 <= ev.page_number <= known_pages):
                violations.append(f"invented_page_reference:{ev.source_file}:{ev.page_number}")

    if violations:
        logger.error(
            "Requirement %s failed deterministic validation: %s - forcing safe NO",
            assessment.requirement_id,
            violations,
        )
        assessment.final_status = "NO"
        assessment.customer_comment = _SAFE_FALLBACK_COMMENT
        assessment.evidence = [e for e in assessment.evidence if e.trust_namespace in _ALLOWED_EVIDENCE_NAMESPACES]
        assessment.reviewer_flags = list(assessment.reviewer_flags) + [
            ReviewerFlag(code="validation_failed", message=v) for v in violations
        ]

    return assessment
