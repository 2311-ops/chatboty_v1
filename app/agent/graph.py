"""Explicit, auditable LangGraph compliance workflow with typed state and a
persistent SQLite checkpointer - not an uncontrolled ReAct loop.

Simplification note (documented, not hidden): retrieve_evidence,
assess_atomic_claims, aggregate_requirement_status, compliance_critic, and
deterministic_validation run as sequential function calls inside one
`assess` graph node (per requirement) rather than as five separate graph
nodes with Send-based fan-out. Every stage still lives in its own tested
module (app/retrieval, app/compliance/classifier.py, app/compliance/
aggregator.py, app/agent/critic.py, app/compliance/validator.py); only the
graph-node granularity of the inner per-requirement loop is coarser than the
one-node-per-stage ideal, in exchange for a much simpler, more reliable
implementation. See README "Known limitations".
"""

import logging
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from langchain_core.language_models import BaseChatModel
from langgraph.graph import END, StateGraph

from app.agent.critic import review_assessment
from app.agent.prompts import PROMPT_VERSION
from app.agent.schemas import (
    AtomicAssessment,
    ComplianceJob,
    CustomerRequirement,
    JobStatus,
    RequirementAssessment,
    TrustNamespace,
)
from app.agent.state import ComplianceState
from app.compliance.aggregator import (
    aggregate_status,
    build_requirement_assessment,
    synthesize_comment,
)
from app.compliance.classifier import classify_claim
from app.compliance.decomposer import decompose_requirement
from app.compliance.extractor import extract_requirements
from app.compliance.validator import validate_assessment
from app.config import Settings
from app.output.filenames import deliverable_basename
from app.output.pdf_exporter import PdfExportError, export_xlsx_to_pdf
from app.output.pdf_validator import validate_pdf as run_pdf_validation
from app.output.template_filler import fill_compliance_template
from app.persistence import jobs as jobs_repo
from app.retrieval.evidence import chunk_to_evidence
from app.retrieval.hybrid_search import hybrid_search

logger = logging.getLogger(__name__)

ALLOWED_UPLOAD_EXTENSIONS = {".pdf", ".docx", ".xlsx", ".xlsm"}
_RETRIEVAL_NAMESPACES = [
    TrustNamespace.TRUSTED_PRODUCT_KNOWLEDGE.value,
    TrustNamespace.APPROVED_COMPANY_COMMITMENTS.value,
    TrustNamespace.PRIOR_ASSESSMENT_EXAMPLES.value,
    # Retrieved for general vendor-context understanding, but classify_claim()
    # never lets this namespace alone support a YES - see require_evidence_for_yes.
    TrustNamespace.COMPANY_BACKGROUND.value,
]

_KNOWLEDGE_UNAVAILABLE_COMMENT = (
    "NO — Not documented in the supplied approved sources. The trusted knowledge "
    "base is not fully configured for this deployment (one or more mandatory "
    "manuals are missing), so no evidence-based assessment can be made yet."
)


def _load_known_page_counts(conn: sqlite3.Connection) -> dict[str, int]:
    rows = conn.execute(
        "SELECT canonical_filename, page_count FROM source_manifest "
        "WHERE ingestion_status = 'found' AND page_count IS NOT NULL"
    ).fetchall()
    return {row["canonical_filename"]: row["page_count"] for row in rows}


def build_compliance_graph(
    *, settings: Settings, conn: sqlite3.Connection, embedder, llm: BaseChatModel, checkpointer
):
    graph: StateGraph = StateGraph(ComplianceState)

    # ---- validate_input ----
    def validate_input(state: ComplianceState) -> ComplianceState:
        path = Path(state["source_path"])
        suffix = Path(state["source_filename"]).suffix.lower()
        if suffix not in ALLOWED_UPLOAD_EXTENSIONS:
            return {
                **state,
                "status": "failed",
                "error_message": f"Unsupported file type: {suffix}",
            }
        if not path.is_file():
            return {
                **state,
                "status": "failed",
                "error_message": "Uploaded file is missing on disk",
            }
        size_mb = path.stat().st_size / (1024 * 1024)
        if size_mb > settings.max_upload_mb:
            return {
                **state,
                "status": "failed",
                "error_message": f"File exceeds MAX_UPLOAD_MB ({settings.max_upload_mb})",
            }
        return {**state, "status": "running"}

    # ---- parse_customer_document + extract_requirements (combined; see module docstring) ----
    def extract_requirements_node(state: ComplianceState) -> ComplianceState:
        try:
            requirements, coverage = extract_requirements(state["source_path"], state["source_filename"])
        except Exception as exc:
            logger.exception("Requirement extraction failed for job %s", state.get("job_id"))
            return {
                **state,
                "status": "failed",
                "error_message": f"Requirement extraction failed: {exc}",
            }
        if not requirements:
            return {
                **state,
                "status": "failed",
                "error_message": "No requirements could be extracted from the document",
            }

        warnings = [w for w in (coverage.warning(),) if w]
        limit = settings.max_requirements_per_job
        if limit is not None and len(requirements) > limit:
            total = len(requirements)
            requirements = requirements[:limit]
            warnings.append(
                f"Only the first {limit} of {total} extracted requirements were processed "
                f"(MAX_REQUIREMENTS_PER_JOB={limit}). Requirements {limit + 1}-{total} were not "
                "evaluated - raise or unset MAX_REQUIREMENTS_PER_JOB to process the full document."
            )

        return {
            **state,
            "requirements": [r.model_dump() for r in requirements],
            "extraction_warning": " ".join(warnings) or None,
        }

    # ---- normalize_and_decompose ----
    def decompose_node(state: ComplianceState) -> ComplianceState:
        requirements = [CustomerRequirement.model_validate(r) for r in state["requirements"]]
        for req in requirements:
            req.atomic_claims = decompose_requirement(
                llm, req, use_llm=settings.llm_decomposition_enabled
            )
        return {**state, "requirements": [r.model_dump() for r in requirements]}

    # ---- retrieve_evidence + assess_atomic_claims + aggregate_requirement_status
    #      + compliance_critic + deterministic_validation (combined; see module docstring) ----
    def assess_node(state: ComplianceState) -> ComplianceState:
        requirements = [CustomerRequirement.model_validate(r) for r in state["requirements"]]
        known_page_counts = _load_known_page_counts(conn)
        knowledge_ready = bool(state.get("knowledge_ready"))
        assessments: list[RequirementAssessment] = []

        for req in requirements:
            atomic_assessments: list[AtomicAssessment] = []
            for claim in req.atomic_claims:
                if not knowledge_ready:
                    atomic_assessments.append(
                        AtomicAssessment(
                            claim_id=claim.claim_id,
                            status="NO",
                            rationale="Trusted knowledge base is not ready (mandatory manuals missing).",
                            missing_elements=["knowledge_unavailable"],
                            evidence=[],
                            confidence=1.0,
                        )
                    )
                    continue
                query = " ".join(claim.search_queries) or claim.claim_text
                hits = hybrid_search(
                    conn,
                    embedder,
                    query,
                    top_k=settings.retrieval_top_k,
                    trust_namespaces=_RETRIEVAL_NAMESPACES,
                    min_score=settings.retrieval_min_score,
                )
                evidence = [chunk_to_evidence(h) for h in hits]
                atomic_assessments.append(
                    classify_claim(
                        llm,
                        claim,
                        evidence,
                        require_evidence_for_yes=settings.require_evidence_for_yes,
                    )
                )

            if knowledge_ready:
                final_status = aggregate_status(atomic_assessments, req.atomic_claims)
                comment = synthesize_comment(
                    llm,
                    req,
                    final_status,
                    atomic_assessments,
                    use_llm=settings.llm_comment_synthesis_enabled,
                )
            else:
                comment = _KNOWLEDGE_UNAVAILABLE_COMMENT

            assessment = build_requirement_assessment(
                req,
                atomic_assessments,
                comment,
                prompt_version=PROMPT_VERSION,
                knowledge_manifest_version=state.get("knowledge_manifest_version", ""),
            )
            assessment = review_assessment(assessment)
            assessment = validate_assessment(assessment, req, known_page_counts)
            assessments.append(assessment)

        return {
            **state,
            "requirements": [r.model_dump() for r in requirements],
            "assessments": [a.model_dump() for a in assessments],
        }

    # ---- fill_excel_template ----
    def fill_template_node(state: ComplianceState) -> ComplianceState:
        requirements = [CustomerRequirement.model_validate(r) for r in state["requirements"]]
        assessments = [RequirementAssessment.model_validate(a) for a in state["assessments"]]
        job_dir = settings.output_dir / state["job_id"]
        job_dir.mkdir(parents=True, exist_ok=True)
        basename = deliverable_basename(state["customer_name"], state["project_name"])
        output_xlsx = job_dir / f"{basename}.xlsx"
        try:
            fill_compliance_template(
                settings.template_path,
                requirements,
                assessments,
                output_xlsx,
                paper_size=settings.pdf_paper_size,
                orientation=settings.pdf_orientation,
                fit_to_width=settings.pdf_fit_to_width,
            )
        except Exception as exc:
            logger.exception("Template filling failed for job %s", state["job_id"])
            return {**state, "status": "failed", "error_message": f"Template filling failed: {exc}"}
        return {**state, "output_xlsx": str(output_xlsx)}

    # ---- export_pdf ----
    def export_pdf_node(state: ComplianceState) -> ComplianceState:
        job_dir = settings.output_dir / state["job_id"]
        basename = deliverable_basename(state["customer_name"], state["project_name"])
        output_pdf = job_dir / f"{basename}.pdf"
        try:
            export_xlsx_to_pdf(Path(state["output_xlsx"]), output_pdf)
            return {**state, "output_pdf": str(output_pdf)}
        except PdfExportError as exc:
            logger.warning("PDF export unavailable for job %s: %s", state["job_id"], exc)
            return {**state, "output_pdf": None, "error_message": str(exc)}

    # ---- validate_pdf ----
    def validate_pdf_node(state: ComplianceState) -> ComplianceState:
        if not state.get("output_pdf"):
            return {**state, "pdf_validation": None}
        result = run_pdf_validation(
            Path(state["output_pdf"]), expected_requirement_count=len(state.get("assessments", []))
        )
        if not result.is_valid:
            logger.error("PDF validation failed for job %s: %s", state["job_id"], result.messages)
        return {
            **state,
            "pdf_validation": {
                "is_valid": result.is_valid,
                "page_count": result.page_count,
                "checks": result.checks,
                "messages": result.messages,
            },
        }

    # ---- save_job ----
    def save_job_node(state: ComplianceState) -> ComplianceState:
        assessments = [RequirementAssessment.model_validate(a) for a in state.get("assessments", [])]
        summary = jobs_repo.summarize(assessments)
        final_status = JobStatus.FAILED if state.get("status") == "failed" else JobStatus.COMPLETED

        jobs_repo.update_job(
            conn,
            state["job_id"],
            status=final_status,
            completed_at=datetime.now(UTC),
            output_xlsx=state.get("output_xlsx"),
            output_pdf=state.get("output_pdf"),
            summary_counts=summary,
            error_message=state.get("error_message"),
        )
        if assessments:
            jobs_repo.save_requirement_assessments(conn, state["job_id"], assessments)
        return {**state, "status": final_status.value}

    graph.add_node("validate_input", validate_input)
    graph.add_node("extract_requirements", extract_requirements_node)
    graph.add_node("decompose", decompose_node)
    graph.add_node("assess", assess_node)
    graph.add_node("fill_template", fill_template_node)
    graph.add_node("export_pdf", export_pdf_node)
    graph.add_node("validate_pdf", validate_pdf_node)
    graph.add_node("save_job", save_job_node)

    def _route(state: ComplianceState) -> str:
        return "failed" if state.get("status") == "failed" else "continue"

    graph.set_entry_point("validate_input")
    graph.add_conditional_edges(
        "validate_input", _route, {"continue": "extract_requirements", "failed": "save_job"}
    )
    graph.add_conditional_edges("extract_requirements", _route, {"continue": "decompose", "failed": "save_job"})
    graph.add_conditional_edges("decompose", _route, {"continue": "assess", "failed": "save_job"})
    graph.add_conditional_edges("assess", _route, {"continue": "fill_template", "failed": "save_job"})
    graph.add_conditional_edges("fill_template", _route, {"continue": "export_pdf", "failed": "save_job"})
    graph.add_edge("export_pdf", "validate_pdf")
    graph.add_edge("validate_pdf", "save_job")
    graph.add_edge("save_job", END)

    return graph.compile(checkpointer=checkpointer)


def build_initial_state(
    *,
    job_id: str,
    customer_name: str,
    project_name: str,
    tender_reference: str | None,
    source_path: str,
    source_filename: str,
    output_language: str,
    knowledge_ready: bool,
    knowledge_manifest_version: str,
) -> ComplianceState:
    return ComplianceState(
        job_id=job_id,
        customer_name=customer_name,
        project_name=project_name,
        tender_reference=tender_reference,
        source_path=source_path,
        source_filename=source_filename,
        output_language=output_language,
        knowledge_ready=knowledge_ready,
        knowledge_manifest_version=knowledge_manifest_version,
        requirements=[],
        assessments=[],
        output_xlsx=None,
        output_pdf=None,
        pdf_validation=None,
        status="pending",
        error_message=None,
    )


def build_job_record(
    *,
    job_id: str,
    customer_name: str,
    project_name: str,
    tender_reference: str | None,
    source_filename: str,
    knowledge_manifest_version: str,
    model_name: str,
) -> ComplianceJob:
    return ComplianceJob(
        job_id=job_id,
        customer_name=customer_name,
        project_name=project_name,
        tender_reference=tender_reference,
        source_filename=source_filename,
        status=JobStatus.PENDING,
        created_at=datetime.now(UTC),
        knowledge_manifest_version=knowledge_manifest_version,
        model_name=model_name,
        prompt_version=PROMPT_VERSION,
    )
