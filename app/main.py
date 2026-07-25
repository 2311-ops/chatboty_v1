"""FastAPI application: Symbiot Technical Sales Compliance Agent."""

import asyncio
import logging
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.agent.graph import build_compliance_graph
from app.agent.prompts import PROMPT_VERSION
from app.api import compliance as compliance_api
from app.api import health as health_api
from app.api import knowledge as knowledge_api
from app.config import get_settings
from app.ingestion.facts_loader import reindex_approved_facts
from app.ingestion.indexer import reindex_manuals
from app.ingestion.manifest import build_manifest
from app.logging_config import configure_logging
from app.persistence import database
from app.persistence.checkpoints import open_checkpointer
from app.retrieval.vector_store import get_embedder

logger = logging.getLogger(__name__)

_STATIC_DIR = Path(__file__).parent / "web" / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    configure_logging(settings.log_level)
    settings.ensure_directories()

    manifest = build_manifest(settings)
    if not manifest.knowledge_ready:
        logger.warning(
            "knowledge_unavailable: one or more mandatory manuals are missing: %s",
            manifest.missing_files,
        )

    conn = database.connect(settings.sqlite_path)
    embedder = get_embedder(str(settings.fastembed_cache_dir))

    try:
        report = reindex_manuals(conn, embedder, manifest)
        logger.info(
            "Manual indexing: %d reindexed, %d unchanged, %d failed, %d total chunks",
            report.files_reindexed,
            report.files_unchanged,
            report.files_failed,
            report.total_chunks,
        )
    except Exception:
        logger.exception("Manual indexing failed at startup")

    try:
        facts_report = reindex_approved_facts(conn, embedder, settings.approved_facts_dir)
        logger.info("Approved-facts indexing: %s", facts_report)
    except Exception:
        logger.exception("Approved-facts indexing failed at startup")

    llm = None
    if settings.llm_provider == "groq":
        from langchain_groq import ChatGroq

        groq_kwargs = {}
        if settings.groq_service_tier:
            groq_kwargs["service_tier"] = settings.groq_service_tier
        llm = ChatGroq(
            model=settings.groq_model,
            api_key=settings.groq_api_key,
            temperature=settings.groq_temperature,
            max_tokens=settings.groq_max_tokens,
            timeout=settings.groq_timeout_seconds,
            max_retries=settings.groq_max_retries,
            **groq_kwargs,
        )
    elif settings.llm_provider == "anthropic":
        from langchain_anthropic import ChatAnthropic

        llm = ChatAnthropic(
            model_name=settings.anthropic_model,
            api_key=settings.anthropic_api_key,
            temperature=settings.anthropic_temperature,
            max_tokens_to_sample=settings.anthropic_max_tokens,
            timeout=settings.anthropic_timeout_seconds,
            max_retries=settings.anthropic_max_retries,
        )
    elif settings.llm_provider == "gemini":
        from langchain_google_genai import ChatGoogleGenerativeAI

        llm = ChatGoogleGenerativeAI(
            model=settings.gemini_model,
            google_api_key=settings.google_api_key,
            temperature=settings.gemini_temperature,
            max_tokens=settings.gemini_max_tokens,
            timeout=settings.gemini_timeout_seconds,
            max_retries=settings.gemini_max_retries,
        )
    elif settings.llm_provider == "openai":
        from langchain_openai import ChatOpenAI

        llm = ChatOpenAI(
            model=settings.openai_model,
            api_key=settings.openai_api_key,
            temperature=settings.openai_temperature,
            max_tokens=settings.openai_max_tokens,
            timeout=settings.openai_timeout_seconds,
            max_retries=settings.openai_max_retries,
        )
    elif settings.llm_provider == "github_models":
        # GitHub Models exposes an OpenAI-compatible endpoint, authenticated
        # with a GitHub PAT (not a normal API key) - reuse ChatOpenAI with a
        # custom base_url rather than a separate SDK/dependency.
        from langchain_openai import ChatOpenAI

        llm = ChatOpenAI(
            model=settings.github_models_model,
            api_key=settings.github_models_token,
            base_url=settings.github_models_base_url,
            temperature=settings.github_models_temperature,
            max_tokens=settings.github_models_max_tokens,
            timeout=settings.github_models_timeout_seconds,
            max_retries=settings.github_models_max_retries,
        )
    else:
        logger.warning(
            "No LLM API key is set - /api/v1/compliance/generate will return 503 until "
            "GROQ_API_KEY, ANTHROPIC_API_KEY, GOOGLE_API_KEY, OPENAI_API_KEY, or "
            "GITHUB_MODELS_TOKEN is configured."
        )

    # Dedicated Gemini client for /api/v1/knowledge/search's answer synthesis.
    # Deliberately independent of settings.llm_provider (which may resolve to
    # Groq for report generation) - this feature always requires its own
    # GOOGLE_API_KEY and never falls back to another provider.
    search_llm = None
    if settings.google_api_key and settings.google_api_key.strip():
        from langchain_google_genai import ChatGoogleGenerativeAI

        search_llm = ChatGoogleGenerativeAI(
            model=settings.gemini_model,
            google_api_key=settings.google_api_key,
            temperature=settings.gemini_temperature,
            max_tokens=settings.gemini_max_tokens,
            timeout=settings.gemini_timeout_seconds,
            max_retries=settings.gemini_max_retries,
        )
    else:
        logger.warning(
            "GOOGLE_API_KEY not set - /api/v1/knowledge/search will return raw excerpts "
            "only, without a synthesized answer."
        )

    app.state.settings = settings
    app.state.manifest_result = manifest
    app.state.conn = conn
    app.state.embedder = embedder
    app.state.llm = llm
    app.state.search_llm = search_llm
    app.state.prompt_version = PROMPT_VERSION
    app.state.graph = None
    app.state.generate_lock = asyncio.Lock()

    async with AsyncExitStack() as stack:
        if llm is not None:
            checkpointer = await stack.enter_async_context(
                open_checkpointer(settings.data_dir / "checkpoints.db", settings.langgraph_aes_key)
            )
            app.state.graph = build_compliance_graph(
                settings=settings, conn=conn, embedder=embedder, llm=llm, checkpointer=checkpointer
            )
        yield

    conn.close()


app = FastAPI(
    title="symbiot-compliance-agent",
    version="0.1.0",
    lifespan=lifespan,
)

app.include_router(health_api.router)
app.include_router(knowledge_api.router)
app.include_router(compliance_api.router)

if _STATIC_DIR.is_dir():
    app.mount("/ui", StaticFiles(directory=str(_STATIC_DIR), html=True), name="ui")
