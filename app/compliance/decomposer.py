"""Splits a customer requirement into independently-classifiable atomic claims.

Uses a small structured-output LLM call rather than naive punctuation
splitting, since compound requirements ("...MFA, RBAC, AES-256 encryption at
rest, TLS 1.2 in transit, and secure audit logging") need semantic splitting,
not just comma splitting.
"""

import logging
import uuid

from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel, Field

from app.agent.schemas import AtomicClaim, CustomerRequirement
from app.llm.rate_limit import invoke_with_quota_pacing
from app.llm.structured import with_structured_output

logger = logging.getLogger(__name__)

_DECOMPOSE_SYSTEM_PROMPT = """\
You decompose a single customer tender requirement sentence into its atomic,
independently-verifiable claims. Each claim must be a single testable
capability or constraint. Do not add claims that are not stated in the text.
Do not resolve or answer the claims - only split them. If the requirement is
already atomic (one single claim), return exactly one claim equal to the
original text (lightly cleaned up, same meaning, no added content).
"""


class _AtomicClaimDraft(BaseModel):
    claim_text: str
    mandatory: bool = Field(
        description="False only if the requirement text itself marks it optional"
    )


class _DecomposedClaims(BaseModel):
    claims: list[_AtomicClaimDraft]


def _single_claim(requirement: CustomerRequirement) -> list[AtomicClaim]:
    return [
        AtomicClaim(
            claim_id=str(uuid.uuid4()),
            claim_text=requirement.normalized_text,
            mandatory=requirement.mandatory,
            search_queries=[requirement.normalized_text],
        )
    ]


def decompose_requirement(
    llm: BaseChatModel, requirement: CustomerRequirement, use_llm: bool = True
) -> list[AtomicClaim]:
    if not use_llm:
        return _single_claim(requirement)

    structured = with_structured_output(llm, _DecomposedClaims)
    try:
        result: _DecomposedClaims = invoke_with_quota_pacing(
            lambda: structured.invoke(
                [
                    ("system", _DECOMPOSE_SYSTEM_PROMPT),
                    ("user", f"Requirement text:\n{requirement.normalized_text}"),
                ]
            )
        )
    except Exception:
        logger.exception(
            "Decomposition failed for requirement %s; falling back to a single atomic claim",
            requirement.requirement_id,
        )
        return _single_claim(requirement)

    if not result.claims:
        return _single_claim(requirement)

    return [
        AtomicClaim(
            claim_id=str(uuid.uuid4()),
            claim_text=draft.claim_text,
            mandatory=draft.mandatory,
            search_queries=[draft.claim_text],
        )
        for draft in result.claims
    ]
