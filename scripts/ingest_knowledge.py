#!/usr/bin/env python
"""CLI: build the source manifest and (re)index all trusted manuals + approved facts.

Usage: uv run python scripts/ingest_knowledge.py
"""

import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import get_settings  # noqa: E402
from app.ingestion.facts_loader import reindex_approved_facts  # noqa: E402
from app.ingestion.indexer import reindex_manuals  # noqa: E402
from app.ingestion.manifest import build_manifest  # noqa: E402
from app.logging_config import configure_logging  # noqa: E402
from app.persistence import database  # noqa: E402
from app.retrieval.vector_store import get_embedder  # noqa: E402


def main() -> int:
    settings = get_settings()
    configure_logging(settings.log_level)
    settings.ensure_directories()

    manifest = build_manifest(settings)
    print(f"knowledge_ready: {manifest.knowledge_ready}")
    if manifest.missing_files:
        print(f"MISSING FILES: {manifest.missing_files}")

    conn = database.connect(settings.sqlite_path)
    embedder = get_embedder(str(settings.fastembed_cache_dir))

    report = reindex_manuals(conn, embedder, manifest)
    print(
        f"Manuals: seen={report.files_seen} reindexed={report.files_reindexed} "
        f"unchanged={report.files_unchanged} failed={report.files_failed} "
        f"pages={report.total_pages} chunks={report.total_chunks} "
        f"scanned_pages_skipped={report.scanned_pages_skipped}"
    )
    if report.failed_files:
        print(f"FAILED FILES: {report.failed_files}")

    facts_report = reindex_approved_facts(conn, embedder, settings.approved_facts_dir)
    print(f"Approved facts: {facts_report}")

    return 0 if manifest.knowledge_ready and not report.failed_files else 1


if __name__ == "__main__":
    logging.getLogger().setLevel(logging.INFO)
    raise SystemExit(main())
