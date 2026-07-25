"""Deterministic aggregation of atomic claim assessments into one requirement-
level compliance status, plus LLM-assisted customer comment synthesis.

The status aggregation itself is pure code - the model is never allowed to
silently override it, per the specification's aggregation rule.
"""

import logging

from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel, Field

from app.agent.prompts import COMMENT_TEMPLATES
from app.agent.schemas import (
    AtomicAssessment,
    AtomicClaim,
    ComplianceStatus,
    CustomerRequirement,
    EvidenceReference,
    RequirementAssessment,
)
from app.llm.rate_limit import invoke_with_quota_pacing
from app.llm.structured import with_structured_output

logger = logging.getLogger(__name__)

_MIN_COMMENT_WORDS = 40
_MAX_COMMENT_WORDS = 140

_OUT_OF_SCOPE_NOTE = {
    "hardware": (
        " Note: this is a hardware manufacturing/physical-component requirement, "
        "outside the scope of a software platform vendor - verify with a hardware "
        "or systems-integration partner rather than treating this as a Symbiot gap."
    ),
    "certification": (
        " Note: this asks for formal third-party certification, which is a "
        "compliance-audit question rather than a product-feature question - "
        "verify directly with the certifying body or a compliance partner."
    ),
}


def aggregate_status(assessments: list[AtomicAssessment], claims: list[AtomicClaim]) -> ComplianceStatus:
    """YES only if every mandatory claim is YES; NO only if no mandatory claim
    is supported at all; PARTIALLY otherwise."""
    mandatory_ids = {c.claim_id for c in claims if c.mandatory}
    relevant = [a for a in assessments if a.claim_id in mandatory_ids] or assessments
    statuses = {a.status for a in relevant}

    if statuses == {"YES"}:
        return "YES"
    if statuses == {"NO"}:
        return "NO"
    return "PARTIALLY"


def collect_evidence(assessments: list[AtomicAssessment]) -> list[EvidenceReference]:
    seen: set[tuple[str, int | None, str | None]] = set()
    evidence: list[EvidenceReference] = []
    for a in assessments:
        for ev in a.evidence:
            key = (ev.source_file, ev.page_number, ev.section)
            if key not in seen:
                seen.add(key)
                evidence.append(ev)
    return evidence


def aggregate_confidence(assessments: list[AtomicAssessment]) -> float:
    if not assessments:
        return 0.0
    return min(a.confidence for a in assessments)


class _CommentDraft(BaseModel):
    comment: str = Field(description="40-140 word customer-facing technical-sales comment")


_FALLBACK_COMMENT = {
    "YES": "Symbiot supports this requirement based on the evidence reviewed. See attached evidence references.",
    "PARTIALLY": "Symbiot partially supports this requirement; some elements require configuration, "
    "integration, or further confirmation. See attached evidence references.",
    "NO": "This capability is not documented in the currently approved Symbiot sources reviewed "
    "for this requirement.",
}


def _evidence_summary(assessments: list[AtomicAssessment]) -> str:
    evidence = collect_evidence(assessments)
    if not evidence:
        return "No direct approved-source evidence was found."
    refs = "; ".join(e.format_compact() for e in evidence[:3])
    return f"Evidence: {refs}."


def _deterministic_comment(final_status: ComplianceStatus, assessments: list[AtomicAssessment]) -> str:
    supported = [a.supported_capability for a in assessments if a.supported_capability]
    missing = [item for a in assessments for item in a.missing_elements]
    conditions = [item for a in assessments for item in a.implementation_conditions]

    parts = [_FALLBACK_COMMENT[final_status]]
    if supported:
        parts.append("Supported capability: " + "; ".join(dict.fromkeys(supported[:3])) + ".")
    if conditions:
        parts.append("Conditions: " + "; ".join(dict.fromkeys(conditions[:3])) + ".")
    if missing:
        parts.append("Missing or unclear: " + "; ".join(dict.fromkeys(missing[:3])) + ".")
    parts.append(_evidence_summary(assessments))
    return " ".join(parts)


def _trim_to_word_range(text: str, min_words: int, max_words: int) -> str:
    words = text.split()
    if len(words) > max_words:
        text = " ".join(words[:max_words])
        if not text.endswith("."):
            text += "."
    return text


def synthesize_comment(
    llm: BaseChatModel,
    requirement: CustomerRequirement,
    final_status: ComplianceStatus,
    assessments: list[AtomicAssessment],
    use_llm: bool = True,
) -> str:
    if not use_llm:
        return _trim_to_word_range(
            _deterministic_comment(final_status, assessments), _MIN_COMMENT_WORDS, _MAX_COMMENT_WORDS
        )

    claim_lines = []
    for a in assessments:
        ev_desc = "; ".join(e.format_compact() for e in a.evidence) or "no direct evidence found"
        claim_lines.append(
            f"- status={a.status} capability={a.supported_capability or 'n/a'} "
            f"missing={a.missing_elements} alt={a.alternative_solution or 'n/a'} evidence={ev_desc}"
        )

    prompt = (
        f"{COMMENT_TEMPLATES}\n\n"
        f"Original requirement text:\n{requirement.original_text}\n\n"
        f"Final aggregated status: {final_status}\n\n"
        "Per-claim assessment details:\n" + "\n".join(claim_lines) + "\n\n"
        "Write ONE customer-facing comment (40-140 words) following the pattern "
        f"for status {final_status}. Do not include internal confidence scores. "
        "Paraphrase, do not quote long passages. Include a compact evidence "
        "reference like 'Evidence: file, p. N, section X'."
    )
    try:
        structured = with_structured_output(llm, _CommentDraft)
        draft = invoke_with_quota_pacing(lambda: structured.invoke(prompt))
        comment = draft.comment.strip()
    except Exception:
        logger.exception(
            "Comment synthesis failed for requirement %s; using fallback",
            requirement.requirement_id,
        )
        comment = _deterministic_comment(final_status, assessments)

    return _trim_to_word_range(comment, _MIN_COMMENT_WORDS, _MAX_COMMENT_WORDS)


def build_requirement_assessment(
    requirement: CustomerRequirement,
    assessments: list[AtomicAssessment],
    comment: str,
    prompt_version: str,
    knowledge_manifest_version: str,
) -> RequirementAssessment:
    final_status = aggregate_status(assessments, requirement.atomic_claims)
    evidence = collect_evidence(assessments)
    confidence = aggregate_confidence(assessments)
    if final_status != "YES":
        note = _OUT_OF_SCOPE_NOTE.get(requirement.requirement_category)
        if note:
            comment = comment + note
    return RequirementAssessment(
        requirement_id=requirement.requirement_id,
        original_text=requirement.original_text,
        final_status=final_status,
        customer_comment=comment,
        requirement_category=requirement.requirement_category,
        atomic_assessments=assessments,
        evidence=evidence,
        confidence=confidence,
        prompt_version=prompt_version,
        knowledge_manifest_version=knowledge_manifest_version,
    )
