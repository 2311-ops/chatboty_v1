"""GET / and GET /health."""

from fastapi import APIRouter, Request
from pydantic import BaseModel

from app.output.fonts import check_font_status
from app.output.pdf_exporter import soffice_available

router = APIRouter()

SERVICE_NAME = "symbiot-compliance-agent"
SERVICE_VERSION = "0.1.0"


class ServiceInfoResponse(BaseModel):
    name: str
    version: str
    docs: str


class HealthResponse(BaseModel):
    service_status: str
    knowledge_ready: bool
    template_ready: bool
    model_configured: bool
    libreoffice_ready: bool
    database_ready: bool
    indexed_document_count: int
    indexed_page_count: int
    prompt_version: str
    font_status: dict
    missing_files: list[str]


@router.get("/", response_model=ServiceInfoResponse)
async def root() -> ServiceInfoResponse:
    return ServiceInfoResponse(name=SERVICE_NAME, version=SERVICE_VERSION, docs="/docs")


@router.get("/health", response_model=HealthResponse)
async def health(request: Request) -> HealthResponse:
    state = request.app.state
    settings = state.settings
    manifest = state.manifest_result

    conn = state.conn
    database_ready = False
    indexed_documents = 0
    indexed_pages = 0
    try:
        row = conn.execute(
            "SELECT COUNT(DISTINCT source_file) AS docs, "
            "COUNT(DISTINCT source_file || '-' || page_number) AS pages "
            "FROM knowledge_chunks"
        ).fetchone()
        indexed_documents = row["docs"] or 0
        indexed_pages = row["pages"] or 0
        database_ready = True
    except Exception:
        database_ready = False

    return HealthResponse(
        service_status="ok",
        knowledge_ready=manifest.knowledge_ready,
        template_ready=manifest.template is not None and manifest.template.ingestion_status == "found",
        model_configured=settings.has_api_key,
        libreoffice_ready=soffice_available(),
        database_ready=database_ready,
        indexed_document_count=indexed_documents,
        indexed_page_count=indexed_pages,
        prompt_version=state.prompt_version,
        font_status=check_font_status(),
        missing_files=manifest.missing_files,
    )
