"""Deterministic compliance critic: reviews each RequirementAssessment for
unsupported claims and overclaims, and can downgrade (never upgrade) a status.

This is rule-based rather than another LLM call, so it is fast, free, and
100% reproducible - which matters for an audit-sensitive compliance gate.
"""

import logging
import re

from app.agent.schemas import RequirementAssessment, ReviewerFlag

logger = logging.getLogger(__name__)

_STANDARDS_KEYWORDS = re.compile(
    r"\b(IEC|ISO|ANSI|ITU-T|NIST|IEC 62443|27001|certificat\w*|complian\w* with)\b", re.IGNORECASE
)
_CERTIFICATION_EVIDENCE_HINT = re.compile(
    r"\b(certificat\w*|declaration of conformity|accredited|compliance report)\b", re.IGNORECASE
)


def review_assessment(assessment: RequirementAssessment) -> RequirementAssessment:
    flags: list[ReviewerFlag] = list(assessment.reviewer_flags)

    if assessment.final_status == "YES" and not assessment.evidence:
        flags.append(
            ReviewerFlag(
                code="yes_without_evidence",
                message="Requirement was aggregated to YES with no evidence references; downgraded.",
            )
        )
        assessment.final_status = "PARTIALLY"
        logger.warning(
            "Critic downgraded requirement %s from YES to PARTIALLY (no evidence)",
            assessment.requirement_id,
        )

    if assessment.final_status == "PARTIALLY":
        has_gap_language = any(
            a.missing_elements or a.implementation_conditions for a in assessment.atomic_assessments
        )
        if not has_gap_language:
            flags.append(
                ReviewerFlag(
                    code="partial_missing_gap_statement",
                    message="PARTIALLY status has no stated gap/condition across atomic assessments.",
                )
            )

    if assessment.final_status == "NO":
        has_explanation = any(
            a.missing_elements or "not documented" in a.rationale.lower() for a in assessment.atomic_assessments
        )
        if not has_explanation and not assessment.evidence:
            flags.append(
                ReviewerFlag(
                    code="no_missing_explanation",
                    message="NO status has neither a contradiction reference nor an explicit "
                    "'no evidence found' explanation.",
                )
            )

    if _STANDARDS_KEYWORDS.search(assessment.original_text) and assessment.final_status == "YES":
        has_cert_evidence = any(_CERTIFICATION_EVIDENCE_HINT.search(e.excerpt) for e in assessment.evidence)
        if not has_cert_evidence:
            flags.append(
                ReviewerFlag(
                    code="standards_overclaim_risk",
                    message="Requirement references a named standard/certification; evidence does not "
                    "clearly show certification/conformance documentation. Downgraded as a precaution.",
                )
            )
            assessment.final_status = "PARTIALLY"

    assessment.reviewer_flags = flags
    return assessment
