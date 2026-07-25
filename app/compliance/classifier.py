"""Classifies one atomic claim against retrieved evidence using structured LLM
output. This is the only place a compliance status is produced -
never parsed from free-form text."""

import logging
import re

from langchain_core.language_models import BaseChatModel

from app.agent.prompts import COMMENT_TEMPLATES, HIGH_RISK_INFERENCE_RULES, RUNTIME_SYSTEM_PROMPT
from app.agent.schemas import (
    AtomicAssessment,
    AtomicClaim,
    ClaimClassification,
    EvidenceReference,
    TrustNamespace,
)
from app.llm.rate_limit import invoke_with_quota_pacing
from app.llm.structured import with_structured_output

logger = logging.getLogger(__name__)

_NO_EVIDENCE_FALLBACK = ClaimClassification(
    status="NO",
    rationale="No relevant evidence was retrieved from the trusted sources for this claim.",
    supported_capability=None,
    missing_elements=["No matching content found in approved Symbiot manuals or facts."],
    implementation_conditions=[],
    alternative_solution=None,
    evidence_indexes=[],
    confidence=0.9,
)

_MODEL_CALL_FAILED_FALLBACK = ClaimClassification(
    status="NO",
    rationale="Automated classification failed for this claim.",
    supported_capability=None,
    missing_elements=["Model call failed; treated conservatively as unsupported."],
    implementation_conditions=[],
    alternative_solution=None,
    evidence_indexes=[],
    confidence=0.0,
)

# Small models occasionally degenerate into repeating one output field until
# the response gets truncated mid-JSON and fails to parse (observed with
# llama-3.1-8b-instant on Groq: "tool_use_failed", repeated
# "supported_capability" values). At temperature=0 a blind retry of the exact
# same prompt tends to reproduce the same degenerate output, so the one retry
# below nudges temperature up to break the repetition loop instead.
_MALFORMED_OUTPUT_RETRY_TEMPERATURE = 0.4


def _is_malformed_structured_output(exc: Exception) -> bool:
    text = str(exc)
    return "tool_use_failed" in text or "Failed to call a function" in text


# Some models (observed with llama-3.1-8b-instant on Groq: ~35% of rows in a
# 55-row test) self-report confidence=0.0 on legitimate, evidence-backed
# classifications - not just on genuine failures - which flattens the
# confidence-sorted review queue into noise since a real failure and a
# merely-under-confident real answer become indistinguishable. This floor,
# derived from retrieval quality (not the model's own self-report), only
# ever raises a suspiciously-low confidence toward what the evidence itself
# supports; it never lowers a confidence the model reported honestly, and it
# stays at 0.0 - the correct "needs review" signal - whenever no evidence was
# cited at all (which is exactly the case for a genuine model-call failure).
_EVIDENCE_CONFIDENCE_FLOOR_WEIGHT = 0.6


def _evidence_confidence_floor(cited_evidence: list[EvidenceReference]) -> float:
    if not cited_evidence:
        return 0.0
    mean_relevance = sum(e.relevance_score for e in cited_evidence) / len(cited_evidence)
    return mean_relevance * _EVIDENCE_CONFIDENCE_FLOOR_WEIGHT


def _format_evidence_block(evidence: list[EvidenceReference]) -> str:
    if not evidence:
        return "No evidence was retrieved for this claim."
    lines = []
    for i, ev in enumerate(evidence):
        lines.append(
            f"[{i}] source={ev.source_file} page={ev.page_number} "
            f"section={ev.section or 'n/a'} namespace={ev.trust_namespace.value}\n"
            f"    excerpt: {ev.excerpt}"
        )
    return "\n".join(lines)


def _coerce_evidence_indexes(indexes: list[int | str] | str | None, evidence_count: int) -> list[int]:
    normalized: list[int] = []
    if indexes is None:
        return normalized
    if isinstance(indexes, str):
        indexes = [match.group(0) for match in re.finditer(r"-?\d+", indexes)]
    for raw_index in indexes:
        try:
            index = int(raw_index)
        except (TypeError, ValueError):
            continue
        if 0 <= index < evidence_count and index not in normalized:
            normalized.append(index)
    return normalized


def _coerce_string_list(value: list[str] | str | None) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.lower() in {"none", "n/a", "null"}:
            return []
        return [stripped] if stripped else []
    return [
        item.strip()
        for item in value
        if item and item.strip() and item.strip().lower() not in {"none", "n/a", "null"}
    ]


def classify_claim(
    llm: BaseChatModel,
    claim: AtomicClaim,
    evidence: list[EvidenceReference],
    require_evidence_for_yes: bool = True,
) -> AtomicAssessment:
    if not evidence:
        classification = _NO_EVIDENCE_FALLBACK
    else:
        structured = with_structured_output(llm, ClaimClassification)
        user_prompt = (
            f"{HIGH_RISK_INFERENCE_RULES}\n\n{COMMENT_TEMPLATES}\n\n"
            f"Atomic claim to classify:\n{claim.claim_text}\n\n"
            f"Retrieved evidence (trusted sources only):\n{_format_evidence_block(evidence)}\n\n"
            "Classify this single claim. Reference evidence by its [index] in "
            "evidence_indexes. If no listed evidence actually supports the claim, "
            "return an empty evidence_indexes list and status NO or PARTIALLY as "
            "appropriate."
        )
        messages = [("system", RUNTIME_SYSTEM_PROMPT), ("user", user_prompt)]
        try:
            classification = invoke_with_quota_pacing(lambda: structured.invoke(messages))
        except Exception as exc:
            if _is_malformed_structured_output(exc):
                logger.warning(
                    "Classification call for claim %s returned malformed structured output; "
                    "retrying once with adjusted sampling.",
                    claim.claim_id,
                )
                try:
                    # A rebound Runnable can't be guaranteed to forward
                    # temperature through a with_structured_output() chain,
                    # so build a real copy of the chat model with the field
                    # overridden instead (pydantic model_copy preserves the
                    # concrete class, so with_structured_output still works).
                    nudged_llm = llm.model_copy(update={"temperature": _MALFORMED_OUTPUT_RETRY_TEMPERATURE})
                    nudged_structured = with_structured_output(nudged_llm, ClaimClassification)
                    classification = invoke_with_quota_pacing(lambda: nudged_structured.invoke(messages))
                except Exception:
                    logger.exception(
                        "Retry after malformed structured output also failed for claim %s", claim.claim_id
                    )
                    classification = _MODEL_CALL_FAILED_FALLBACK
            else:
                logger.exception("Classification call failed for claim %s", claim.claim_id)
                classification = _MODEL_CALL_FAILED_FALLBACK

    evidence_indexes = _coerce_evidence_indexes(classification.evidence_indexes, len(evidence))
    cited_evidence = [evidence[i] for i in evidence_indexes]

    # Deterministic safety net: never allow YES to leave this function with no evidence,
    # and never let secondary/marketing-sourced company background (retrieved for
    # general vendor context, not verified manufacturer documentation) be the sole
    # support for an affirmative claim.
    status = classification.status
    if status == "YES" and require_evidence_for_yes:
        authoritative_evidence = [
            e for e in cited_evidence if e.trust_namespace != TrustNamespace.COMPANY_BACKGROUND
        ]
        if not cited_evidence:
            status = "PARTIALLY"
            classification.missing_elements = _coerce_string_list(classification.missing_elements)
            classification.missing_elements.append(
                "Downgraded from YES: no cited evidence accompanied the affirmative classification."
            )
        elif not authoritative_evidence:
            status = "PARTIALLY"
            classification.missing_elements = _coerce_string_list(classification.missing_elements)
            classification.missing_elements.append(
                "Downgraded from YES: only supplementary company-background evidence was cited, "
                "not an official trusted manual."
            )

    confidence = max(classification.confidence, _evidence_confidence_floor(cited_evidence))

    return AtomicAssessment(
        claim_id=claim.claim_id,
        status=status,
        rationale=classification.rationale,
        supported_capability=classification.supported_capability,
        missing_elements=_coerce_string_list(classification.missing_elements),
        implementation_conditions=_coerce_string_list(classification.implementation_conditions),
        alternative_solution=classification.alternative_solution,
        evidence=cited_evidence,
        confidence=confidence,
    )
