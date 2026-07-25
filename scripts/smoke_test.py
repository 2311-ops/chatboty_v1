#!/usr/bin/env python
"""End-to-end smoke test against the reference template/RFP.

With GOOGLE_API_KEY set: runs the real LangGraph pipeline (extraction ->
decomposition -> retrieval -> Gemini classification -> aggregation -> critic
-> validation -> template fill -> PDF export -> PDF validation) and reports
results, including a scan for unsupported YES decisions.

Without GOOGLE_API_KEY: extraction, template filling, PDF export, and PDF
validation are still exercised end-to-end, but compliance decisions are
deterministic fixtures (not real semantic classification) - this is
explicitly reported, per the specification, rather than silently skipped.

Usage: uv run python scripts/smoke_test.py
"""

import asyncio
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.agent.prompts import PROMPT_VERSION  # noqa: E402
from app.compliance.extractor import extract_requirements  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.ingestion.facts_loader import reindex_approved_facts  # noqa: E402
from app.ingestion.indexer import reindex_manuals  # noqa: E402
from app.ingestion.manifest import build_manifest  # noqa: E402
from app.logging_config import configure_logging  # noqa: E402
from app.output.filenames import deliverable_basename  # noqa: E402
from app.output.pdf_exporter import (  # noqa: E402
    PdfExportError,
    export_xlsx_to_pdf,
    soffice_available,
)
from app.output.pdf_validator import validate_pdf  # noqa: E402
from app.output.template_filler import fill_compliance_template  # noqa: E402
from app.persistence import database  # noqa: E402
from app.retrieval.vector_store import get_embedder  # noqa: E402


def _fixture_assessment(requirement, index: int):
    from app.agent.schemas import RequirementAssessment

    pattern = ["YES", "PARTIALLY", "NO"]
    status = pattern[index % 3]
    comment = {
        "YES": "FIXTURE: deterministic placeholder comment for smoke-testing template/PDF generation "
        "without a live model call. This is not a real compliance assessment.",
        "PARTIALLY": "FIXTURE: deterministic placeholder comment for smoke-testing template/PDF "
        "generation without a live model call. This is not a real compliance assessment.",
        "NO": "NO — Not documented in the supplied approved sources. FIXTURE placeholder for "
        "smoke-testing without a live model call.",
    }[status]
    return RequirementAssessment(
        requirement_id=requirement.requirement_id,
        original_text=requirement.original_text,
        final_status=status,
        customer_comment=comment,
        atomic_assessments=[],
        evidence=[],
        confidence=0.0,
        prompt_version=PROMPT_VERSION,
        knowledge_manifest_version="fixture",
    )


async def run_with_real_model(settings, manifest, conn, embedder) -> int:
    from langchain_google_genai import ChatGoogleGenerativeAI

    from app.agent.graph import build_compliance_graph, build_initial_state
    from app.persistence.checkpoints import open_checkpointer

    llm = ChatGoogleGenerativeAI(
        model=settings.gemini_model,
        google_api_key=settings.google_api_key,
        temperature=settings.gemini_temperature,
        max_tokens=settings.gemini_max_tokens,
        timeout=settings.gemini_timeout_seconds,
        max_retries=settings.gemini_max_retries,
    )

    job_id = str(uuid.uuid4())
    source_path = settings.template_path
    async with open_checkpointer(settings.data_dir / "checkpoints.db", settings.langgraph_aes_key) as cp:
        graph = build_compliance_graph(settings=settings, conn=conn, embedder=embedder, llm=llm, checkpointer=cp)
        state = build_initial_state(
            job_id=job_id,
            customer_name="Ethiopian Airlines",
            project_name="Bole Airport Smart Metering",
            tender_reference="RFP-2025-Electrical-Consumption",
            source_path=str(source_path),
            source_filename=source_path.name,
            output_language="English",
            knowledge_ready=manifest.knowledge_ready,
            knowledge_manifest_version=manifest.manifest_version,
        )
        result = await graph.ainvoke(state, config={"configurable": {"thread_id": job_id}})

    print(f"\nModel: {settings.gemini_model}   Prompt version: {PROMPT_VERSION}")
    print(f"Job status: {result.get('status')}")
    print(f"Requirements extracted: {len(result.get('requirements', []))}")
    assessments = result.get("assessments", [])
    yes = sum(1 for a in assessments if a["final_status"] == "YES")
    partially = sum(1 for a in assessments if a["final_status"] == "PARTIALLY")
    no = sum(1 for a in assessments if a["final_status"] == "NO")
    print(f"Summary: YES={yes} PARTIALLY={partially} NO={no}")

    unsupported_yes = [a for a in assessments if a["final_status"] == "YES" and not a.get("evidence")]
    if unsupported_yes:
        print(f"WARNING: {len(unsupported_yes)} YES decision(s) with no evidence slipped through!")
    else:
        print("No unsupported YES decisions found.")

    print(f"Output XLSX: {result.get('output_xlsx')}")
    print(f"Output PDF: {result.get('output_pdf')}")
    if result.get("pdf_validation"):
        print(f"PDF validation: {result['pdf_validation']}")
    return 0 if result.get("status") == "completed" else 1


def run_with_fixtures(settings, manifest) -> int:
    print("\nNo GOOGLE_API_KEY configured - running with DETERMINISTIC FIXTURE assessments.")
    print("Live semantic compliance classification was NOT tested in this run.\n")

    source_path = settings.template_path
    requirements, coverage = extract_requirements(str(source_path), source_path.name)
    print(f"Requirements extracted: {len(requirements)}")
    if coverage.warning():
        print(f"Extraction coverage warning: {coverage.warning()}")

    assessments = [_fixture_assessment(r, i) for i, r in enumerate(requirements)]

    job_dir = settings.output_dir / "smoke-test-fixture"
    job_dir.mkdir(parents=True, exist_ok=True)
    basename = deliverable_basename("Ethiopian Airlines", "Bole Airport Smart Metering (FIXTURE)")
    output_xlsx = job_dir / f"{basename}.xlsx"
    fill_compliance_template(
        settings.template_path,
        requirements,
        assessments,
        output_xlsx,
        paper_size=settings.pdf_paper_size,
        orientation=settings.pdf_orientation,
        fit_to_width=settings.pdf_fit_to_width,
    )
    print(f"Output XLSX: {output_xlsx}")

    if not soffice_available():
        print("LibreOffice not available on this host - skipping PDF export (expected outside Docker).")
        return 0

    output_pdf = job_dir / f"{basename}.pdf"
    try:
        export_xlsx_to_pdf(output_xlsx, output_pdf)
    except PdfExportError as exc:
        print(f"PDF export failed: {exc}")
        return 1
    print(f"Output PDF: {output_pdf}")

    result = validate_pdf(output_pdf, expected_requirement_count=len(assessments))
    print(f"PDF validation: is_valid={result.is_valid} pages={result.page_count} checks={result.checks}")
    if result.messages:
        for m in result.messages:
            print(f"  - {m}")
    return 0 if result.is_valid else 1


def main() -> int:
    settings = get_settings()
    configure_logging(settings.log_level)
    settings.ensure_directories()

    manifest = build_manifest(settings)
    print(f"knowledge_ready: {manifest.knowledge_ready}")
    if manifest.missing_files:
        print(f"MISSING FILES: {manifest.missing_files}")
        return 1

    conn = database.connect(settings.sqlite_path)
    embedder = get_embedder(str(settings.fastembed_cache_dir))
    reindex_manuals(conn, embedder, manifest)
    reindex_approved_facts(conn, embedder, settings.approved_facts_dir)

    if settings.has_api_key:
        return asyncio.run(run_with_real_model(settings, manifest, conn, embedder))
    return run_with_fixtures(settings, manifest)


if __name__ == "__main__":
    raise SystemExit(main())
