"""POST /api/v1/compliance/generate and job status/download endpoints."""

import logging
import re
import uuid
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from app.agent.graph import ALLOWED_UPLOAD_EXTENSIONS, build_initial_state, build_job_record
from app.agent.schemas import JobStatus, SummaryCounts
from app.compliance.summarizer import (
    ComplianceReportSummary,
    normalize_summary_language,
    summarize_compliance_report,
)
from app.output.filenames import safe_slug
from app.persistence import jobs as jobs_repo

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/compliance", tags=["compliance"])

_JOB_ID_RE = re.compile(r"^[0-9a-fA-F-]{36}$")


class SummaryCountsResponse(BaseModel):
    total_requirements: int
    yes: int
    partially: int
    no: int
    out_of_scope_count: int
    software_scope_yes: int
    software_scope_partially: int
    software_scope_no: int


class GenerateResponse(BaseModel):
    job_id: str
    job_status: str
    summary_counts: SummaryCountsResponse
    pdf_download_url: str | None
    xlsx_download_url: str | None
    pdf_validation: dict | None
    error_message: str | None
    extraction_warning: str | None


class JobStatusResponse(BaseModel):
    job_id: str
    customer_name: str
    project_name: str
    status: str
    summary_counts: SummaryCountsResponse
    output_xlsx_available: bool
    output_pdf_available: bool
    error_message: str | None


class ComplianceSummaryResponse(BaseModel):
    job_id: str
    customer_name: str
    project_name: str
    language: str
    summary_counts: SummaryCountsResponse
    summary: ComplianceReportSummary


class ReviewQueueItem(BaseModel):
    requirement_id: str
    original_text: str
    final_status: str
    confidence: float
    customer_comment: str
    requirement_category: str


class ReviewQueueResponse(BaseModel):
    job_id: str
    items: list[ReviewQueueItem]


def _validate_job_id(job_id: str) -> None:
    if not _JOB_ID_RE.match(job_id):
        raise HTTPException(status_code=404, detail="Job not found")


@router.post("/generate", response_model=GenerateResponse)
async def generate_compliance_report(
    request: Request,
    file: UploadFile = File(...),
    customer_name: str = Form(...),
    project_name: str = Form(...),
    tender_reference: str | None = Form(default=None),
    output_language: str = Form(default="English"),
) -> GenerateResponse:
    state_app = request.app.state
    settings = state_app.settings

    original_filename = file.filename or "upload"
    suffix = Path(original_filename).suffix.lower()
    if suffix not in ALLOWED_UPLOAD_EXTENSIONS:
        raise HTTPException(status_code=415, detail=f"Unsupported file type '{suffix}'. Allowed: PDF, DOCX, XLSX.")

    if state_app.graph is None:
        raise HTTPException(
            status_code=503,
            detail="Agent is not ready: no LLM API key is configured "
            "(GROQ_API_KEY, ANTHROPIC_API_KEY, GOOGLE_API_KEY, OPENAI_API_KEY, or "
            "GITHUB_MODELS_TOKEN).",
        )
    if state_app.generate_lock.locked():
        raise HTTPException(
            status_code=409,
            detail=(
                "Another compliance report is already generating. "
                "Wait for it to finish before starting a new one."
            ),
        )

    async with state_app.generate_lock:
        job_id = str(uuid.uuid4())
        upload_dir = settings.data_dir / "uploads" / job_id
        upload_dir.mkdir(parents=True, exist_ok=True)
        safe_name = safe_slug(Path(original_filename).stem) + suffix
        upload_path = upload_dir / safe_name

        max_bytes = settings.max_upload_mb * 1024 * 1024
        size = 0
        with upload_path.open("wb") as f:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > max_bytes:
                    f.close()
                    upload_path.unlink(missing_ok=True)
                    raise HTTPException(
                        status_code=413, detail=f"File exceeds MAX_UPLOAD_MB ({settings.max_upload_mb})"
                    )
                f.write(chunk)

        manifest = state_app.manifest_result
        job = build_job_record(
            job_id=job_id,
            customer_name=customer_name,
            project_name=project_name,
            tender_reference=tender_reference,
            source_filename=original_filename,
            knowledge_manifest_version=manifest.manifest_version,
            model_name=settings.llm_model_name,
        )
        jobs_repo.create_job(state_app.conn, job)

        initial_state = build_initial_state(
            job_id=job_id,
            customer_name=customer_name,
            project_name=project_name,
            tender_reference=tender_reference,
            source_path=str(upload_path),
            source_filename=original_filename,
            output_language=output_language,
            knowledge_ready=manifest.knowledge_ready,
            knowledge_manifest_version=manifest.manifest_version,
        )

        try:
            result = await state_app.graph.ainvoke(initial_state, config={"configurable": {"thread_id": job_id}})
        except Exception as exc:
            logger.exception("Compliance job %s crashed", job_id)
            jobs_repo.update_job(state_app.conn, job_id, status="failed", error_message=str(exc))
            raise HTTPException(status_code=500, detail="The compliance job failed unexpectedly.") from exc

        stored_job = jobs_repo.get_job(state_app.conn, job_id)
        summary = stored_job.summary_counts if stored_job else None

    return GenerateResponse(
        job_id=job_id,
        job_status=result.get("status", "unknown"),
        summary_counts=SummaryCountsResponse(
            **(summary.model_dump() if summary else SummaryCounts().model_dump())
        ),
        pdf_download_url=f"/api/v1/compliance/{job_id}/pdf" if result.get("output_pdf") else None,
        xlsx_download_url=f"/api/v1/compliance/{job_id}/xlsx" if result.get("output_xlsx") else None,
        pdf_validation=result.get("pdf_validation"),
        error_message=result.get("error_message"),
        extraction_warning=result.get("extraction_warning"),
    )


@router.get("/{job_id}", response_model=JobStatusResponse)
async def get_job_status(request: Request, job_id: str) -> JobStatusResponse:
    _validate_job_id(job_id)
    job = jobs_repo.get_job(request.app.state.conn, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return JobStatusResponse(
        job_id=job.job_id,
        customer_name=job.customer_name,
        project_name=job.project_name,
        status=job.status.value if hasattr(job.status, "value") else job.status,
        summary_counts=SummaryCountsResponse(**job.summary_counts.model_dump()),
        output_xlsx_available=bool(job.output_xlsx and Path(job.output_xlsx).is_file()),
        output_pdf_available=bool(job.output_pdf and Path(job.output_pdf).is_file()),
        error_message=job.error_message,
    )


@router.get("/{job_id}/review-queue", response_model=ReviewQueueResponse)
async def get_review_queue(request: Request, job_id: str) -> ReviewQueueResponse:
    """Rows sorted lowest-confidence-first, so a sales reviewer can prioritize
    the assessments the model itself is least sure about instead of reading
    every row top to bottom. Pure sort over already-stored assessments - no
    LLM call, no new tokens."""
    _validate_job_id(job_id)
    job = jobs_repo.get_job(request.app.state.conn, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")

    assessments = jobs_repo.get_requirement_assessment_models(request.app.state.conn, job_id)
    ordered = sorted(assessments, key=lambda a: a.confidence)
    return ReviewQueueResponse(
        job_id=job_id,
        items=[
            ReviewQueueItem(
                requirement_id=a.requirement_id,
                original_text=a.original_text,
                final_status=a.final_status,
                confidence=a.confidence,
                customer_comment=a.customer_comment,
                requirement_category=a.requirement_category,
            )
            for a in ordered
        ],
    )


async def _summarize_job(request: Request, job_id: str, language: str = "en") -> ComplianceSummaryResponse:
    _validate_job_id(job_id)
    try:
        normalized_language = normalize_summary_language(language)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    state_app = request.app.state
    job = jobs_repo.get_job(state_app.conn, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    status = job.status.value if hasattr(job.status, "value") else job.status
    if status != JobStatus.COMPLETED.value:
        raise HTTPException(status_code=409, detail="The compliance job must be completed before summarizing.")
    if state_app.llm is None:
        raise HTTPException(
            status_code=503,
            detail="Agent is not ready: no LLM API key is configured "
            "(GROQ_API_KEY, ANTHROPIC_API_KEY, GOOGLE_API_KEY, OPENAI_API_KEY, or "
            "GITHUB_MODELS_TOKEN).",
        )

    assessments = jobs_repo.get_requirement_assessment_models(state_app.conn, job_id)
    if not assessments:
        raise HTTPException(status_code=409, detail="No requirement assessments are available for this job.")

    try:
        summary = summarize_compliance_report(
            state_app.llm,
            customer_name=job.customer_name,
            project_name=job.project_name,
            assessments=assessments,
            use_llm=state_app.settings.llm_summary_synthesis_enabled,
            language=normalized_language,
        )
    except Exception as exc:
        logger.exception("Compliance summary generation failed for job %s", job_id)
        raise HTTPException(status_code=500, detail="The compliance summary could not be generated.") from exc

    return ComplianceSummaryResponse(
        job_id=job.job_id,
        customer_name=job.customer_name,
        project_name=job.project_name,
        language=normalized_language,
        summary_counts=SummaryCountsResponse(**job.summary_counts.model_dump()),
        summary=summary,
    )


@router.post("/{job_id}/summary", response_model=ComplianceSummaryResponse)
async def summarize_job(
    request: Request,
    job_id: str,
    language: str = Query(default="en", description="Summary language: en or ar."),
) -> ComplianceSummaryResponse:
    return await _summarize_job(request, job_id, language=language)


@router.get("/{job_id}/summary", response_model=ComplianceSummaryResponse)
async def summarize_job_from_browser(
    request: Request,
    job_id: str,
    language: str = Query(default="en", description="Summary language: en or ar."),
) -> ComplianceSummaryResponse:
    return await _summarize_job(request, job_id, language=language)


@router.get("/{job_id}/pdf")
async def get_job_pdf(request: Request, job_id: str) -> FileResponse:
    _validate_job_id(job_id)
    job = jobs_repo.get_job(request.app.state.conn, job_id)
    if job is None or not job.output_pdf:
        raise HTTPException(status_code=404, detail="PDF not available for this job")
    path = Path(job.output_pdf)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="PDF file is missing on disk")
    download_name = f"{safe_slug(job.customer_name)}_{safe_slug(job.project_name)}_Technical_Compliance.pdf"
    return FileResponse(path, media_type="application/pdf", filename=download_name)


@router.get("/{job_id}/xlsx")
async def get_job_xlsx(request: Request, job_id: str) -> FileResponse:
    _validate_job_id(job_id)
    job = jobs_repo.get_job(request.app.state.conn, job_id)
    if job is None or not job.output_xlsx:
        raise HTTPException(status_code=404, detail="Workbook not available for this job")
    path = Path(job.output_xlsx)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Workbook file is missing on disk")
    download_name = f"{safe_slug(job.customer_name)}_{safe_slug(job.project_name)}_Technical_Compliance.xlsx"
    return FileResponse(
        path,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename=download_name,
    )
