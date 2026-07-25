"""Validated Pydantic schemas for the compliance pipeline.

These are the only way structured data moves between pipeline stages -
compliance decisions are never parsed from unvalidated free-form text.
"""

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field

ComplianceStatus = Literal["YES", "PARTIALLY", "NO"]


class TrustNamespace(StrEnum):
    """Strictly separated knowledge namespaces - never mixed at query time."""

    TRUSTED_PRODUCT_KNOWLEDGE = "trusted_product_knowledge"
    APPROVED_COMPANY_COMMITMENTS = "approved_company_commitments"
    CUSTOMER_JOB_DOCUMENTS = "customer_job_documents"
    PRIOR_ASSESSMENT_EXAMPLES = "prior_assessment_examples"
    # Secondary/marketing-sourced company context (e.g. public product-portfolio
    # research) - retrievable so the model understands the vendor's broader
    # business, but never sufficient on its own to support a YES verdict; see
    # the require_evidence_for_yes check in app/compliance/classifier.py.
    COMPANY_BACKGROUND = "company_background"


class VerificationStatus(StrEnum):
    MACHINE_EXTRACTED = "machine_extracted"
    APPROVED = "approved"
    REJECTED = "rejected"


# --------------------------------------------------------------------------
# Knowledge chunks (retrieval unit)
# --------------------------------------------------------------------------


class KnowledgeChunk(BaseModel):
    chunk_id: str
    source_file: str
    source_title: str | None = None
    source_version: str | None = None
    source_date: str | None = None
    page_number: int | None = None
    printed_page_label: str | None = None
    section_heading: str | None = None
    subsection_heading: str | None = None
    chunk_text: str
    chunk_hash: str
    document_hash: str
    trust_namespace: TrustNamespace
    ingestion_timestamp: datetime


class EvidenceReference(BaseModel):
    source_file: str
    page_number: int | None = None
    section: str | None = None
    excerpt: str = Field(default="", description="Short supporting excerpt, not the full chunk")
    relevance_score: float = 0.0
    trust_namespace: TrustNamespace
    document_version: str | None = None

    def format_compact(self) -> str:
        """Compact 'filename, p. N, section X' string for the visible PDF/comment."""
        parts = [self.source_file]
        if self.page_number is not None:
            parts.append(f"p. {self.page_number}")
        if self.section:
            parts.append(f"section {self.section}")
        return ", ".join(parts)


# --------------------------------------------------------------------------
# Capability fact registry
# --------------------------------------------------------------------------


class CapabilityFact(BaseModel):
    fact_id: str
    product_family: str = "Symbiot"
    module_name: str
    capability_name: str
    capability_description: str
    supported_conditions: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    configuration_dependencies: list[str] = Field(default_factory=list)
    integration_dependencies: list[str] = Field(default_factory=list)
    deployment_dependencies: list[str] = Field(default_factory=list)
    evidence_references: list[EvidenceReference] = Field(default_factory=list)
    source_version: str | None = None
    verification_status: VerificationStatus = VerificationStatus.MACHINE_EXTRACTED
    approved_by: str | None = None
    created_at: datetime
    updated_at: datetime


# --------------------------------------------------------------------------
# Customer requirement extraction
# --------------------------------------------------------------------------


class AtomicClaim(BaseModel):
    claim_id: str
    claim_text: str
    mandatory: bool = True
    search_queries: list[str] = Field(default_factory=list)
    expected_evidence_type: str | None = None


class CustomerRequirement(BaseModel):
    requirement_id: str
    sequence_number: int
    section_number: str | None = None
    parent_section: str | None = None
    original_text: str
    normalized_text: str
    source_file: str
    source_page: int | None = None
    source_sheet: str | None = None
    source_cell: str | None = None
    # "software" | "hardware" | "certification" - set deterministically by
    # app.compliance.scope_classifier at extraction time. Distinguishes a
    # gap the product could plausibly document from a hardware-manufacturing
    # or third-party-certification claim outside a software vendor's scope.
    requirement_category: str = "software"
    mandatory: bool = True
    atomic_claims: list[AtomicClaim] = Field(default_factory=list)


# --------------------------------------------------------------------------
# Assessment
# --------------------------------------------------------------------------


class AtomicAssessment(BaseModel):
    claim_id: str
    status: ComplianceStatus
    rationale: str
    supported_capability: str | None = None
    missing_elements: list[str] = Field(default_factory=list)
    implementation_conditions: list[str] = Field(default_factory=list)
    alternative_solution: str | None = None
    evidence: list[EvidenceReference] = Field(default_factory=list)
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)


class ReviewerFlag(BaseModel):
    code: str
    message: str


class RequirementAssessment(BaseModel):
    requirement_id: str
    original_text: str
    final_status: ComplianceStatus
    customer_comment: str
    requirement_category: str = "software"
    atomic_assessments: list[AtomicAssessment] = Field(default_factory=list)
    evidence: list[EvidenceReference] = Field(default_factory=list)
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    reviewer_flags: list[ReviewerFlag] = Field(default_factory=list)
    prompt_version: str | None = None
    knowledge_manifest_version: str | None = None


# --------------------------------------------------------------------------
# Structured-output contract for the classifier call (one atomic claim)
# --------------------------------------------------------------------------


class ClaimClassification(BaseModel):
    """The exact schema the LLM must return for one atomic claim - validated,
    never parsed from free text."""

    status: ComplianceStatus
    rationale: str = Field(description="1-2 sentence internal rationale, not shown to the customer")
    supported_capability: str | None = Field(
        description="Symbiot module/capability that supports this claim, if any"
    )
    missing_elements: list[str] | str | None
    implementation_conditions: list[str] | str | None
    alternative_solution: str | None
    evidence_indexes: list[int | str] | str | None = Field(
        description="Indexes into the evidence list provided in the prompt that support this claim",
    )
    confidence: float = Field(ge=0.0, le=1.0)


# --------------------------------------------------------------------------
# Job tracking
# --------------------------------------------------------------------------


class JobStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class SummaryCounts(BaseModel):
    total_requirements: int = 0
    yes: int = 0
    partially: int = 0
    no: int = 0
    # Hardware/certification requirements are still classified honestly above
    # (a gap is still a gap) - these fields let the report also present a
    # software-scope rate that excludes claims a software vendor was never
    # going to satisfy through product documentation alone.
    out_of_scope_count: int = 0
    software_scope_yes: int = 0
    software_scope_partially: int = 0
    software_scope_no: int = 0


class ComplianceJob(BaseModel):
    job_id: str
    customer_name: str
    project_name: str
    tender_reference: str | None = None
    source_filename: str
    status: JobStatus = JobStatus.PENDING
    created_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None
    knowledge_manifest_version: str | None = None
    model_name: str | None = None
    prompt_version: str | None = None
    output_xlsx: str | None = None
    output_pdf: str | None = None
    summary_counts: SummaryCounts = Field(default_factory=SummaryCounts)
    error_message: str | None = None
