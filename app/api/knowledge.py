"""GET /api/v1/knowledge/status, GET /api/v1/knowledge/search, and
POST /api/v1/knowledge/reindex (admin-only)."""

import logging

from fastapi import APIRouter, Header, HTTPException, Query, Request
from pydantic import BaseModel

from app.agent.schemas import TrustNamespace
from app.ingestion.facts_loader import reindex_approved_facts
from app.ingestion.indexer import reindex_manuals
from app.ingestion.manifest import build_manifest
from app.retrieval.hybrid_search import hybrid_search

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/knowledge", tags=["knowledge"])

# Same trusted namespaces the compliance classifier retrieves against
# (app/agent/graph.py _RETRIEVAL_NAMESPACES) - a manual search must never
# surface customer-job documents as if they were approved product evidence.
_SEARCH_NAMESPACES = [
    TrustNamespace.TRUSTED_PRODUCT_KNOWLEDGE.value,
    TrustNamespace.APPROVED_COMPANY_COMMITMENTS.value,
    TrustNamespace.PRIOR_ASSESSMENT_EXAMPLES.value,
    TrustNamespace.COMPANY_BACKGROUND.value,
]


class ManifestEntryResponse(BaseModel):
    canonical_filename: str
    ingestion_status: str
    file_size: int | None
    page_count: int | None
    worksheet_count: int | None
    document_title: str | None
    document_date: str | None
    ingestion_timestamp: str
    trust_namespace: str


class KnowledgeStatusResponse(BaseModel):
    knowledge_ready: bool
    manifest_version: str
    missing_files: list[str]
    manuals: list[ManifestEntryResponse]
    background: list[ManifestEntryResponse]
    template: ManifestEntryResponse | None
    reference_input: ManifestEntryResponse | None


def _to_response(entry) -> ManifestEntryResponse | None:
    if entry is None:
        return None
    return ManifestEntryResponse(
        canonical_filename=entry.canonical_filename,
        ingestion_status=entry.ingestion_status,
        file_size=entry.file_size,
        page_count=entry.page_count,
        worksheet_count=entry.worksheet_count,
        document_title=entry.document_title,
        document_date=entry.document_date,
        ingestion_timestamp=entry.ingestion_timestamp,
        trust_namespace=entry.trust_namespace,
    )


@router.get("/status", response_model=KnowledgeStatusResponse)
async def knowledge_status(request: Request) -> KnowledgeStatusResponse:
    manifest = request.app.state.manifest_result
    return KnowledgeStatusResponse(
        knowledge_ready=manifest.knowledge_ready,
        manifest_version=manifest.manifest_version,
        missing_files=manifest.missing_files,
        manuals=[_to_response(m) for m in manifest.manuals],
        background=[_to_response(m) for m in manifest.background],
        template=_to_response(manifest.template),
        reference_input=_to_response(manifest.reference_input),
    )


class SearchResultResponse(BaseModel):
    source_file: str
    page_number: int | None
    section: str | None
    excerpt: str
    score: float
    trust_namespace: str


class KnowledgeSearchResponse(BaseModel):
    query: str
    results: list[SearchResultResponse]


@router.get("/search", response_model=KnowledgeSearchResponse)
async def search_knowledge(
    request: Request,
    q: str = Query(..., min_length=1, description="What does Symbiot support for X?"),
    top_k: int = Query(default=5, ge=1, le=20),
) -> KnowledgeSearchResponse:
    """Self-serve lookup against the trusted manuals for a sales rep on a live
    call - lexical + semantic retrieval only, the same retrieval step the
    compliance pipeline already pays for during classification, exposed
    standalone. No LLM call, no generation, no new tokens."""
    state_app = request.app.state
    hits = hybrid_search(
        state_app.conn,
        state_app.embedder,
        q,
        top_k=top_k,
        trust_namespaces=_SEARCH_NAMESPACES,
    )
    return KnowledgeSearchResponse(
        query=q,
        results=[
            SearchResultResponse(
                source_file=hit.source_file,
                page_number=hit.page_number,
                section=hit.section_heading,
                excerpt=hit.chunk_text[:400],
                score=hit.score,
                trust_namespace=hit.trust_namespace,
            )
            for hit in hits
        ],
    )


class ReindexResponse(BaseModel):
    knowledge_ready: bool
    manifest_version: str
    files_reindexed: int
    files_unchanged: int
    files_failed: int
    total_chunks: int
    facts_entries_indexed: int


@router.post("/reindex", response_model=ReindexResponse)
async def reindex_knowledge(request: Request, x_admin_token: str | None = Header(default=None)) -> ReindexResponse:
    settings = request.app.state.settings
    if not settings.admin_token or x_admin_token != settings.admin_token:
        raise HTTPException(status_code=403, detail="A valid X-Admin-Token header is required.")

    manifest = build_manifest(settings)
    report = reindex_manuals(request.app.state.conn, request.app.state.embedder, manifest)
    facts_report = reindex_approved_facts(
        request.app.state.conn, request.app.state.embedder, settings.approved_facts_dir
    )

    request.app.state.manifest_result = manifest
    logger.info("Manual reindex triggered: %s", report)

    return ReindexResponse(
        knowledge_ready=manifest.knowledge_ready,
        manifest_version=manifest.manifest_version,
        files_reindexed=report.files_reindexed,
        files_unchanged=report.files_unchanged,
        files_failed=report.files_failed,
        total_chunks=report.total_chunks,
        facts_entries_indexed=facts_report.get("entries_indexed", 0),
    )
