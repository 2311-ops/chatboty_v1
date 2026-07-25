"""Ties together manifest discovery, parsing, chunking, embedding, and
persistence into one idempotent reindex operation.

Re-indexes a manual only when its SHA-256 hash has changed since the last run;
unchanged files are left untouched, as required.
"""

import logging
import sqlite3
from dataclasses import dataclass, field

from fastembed import TextEmbedding

from app.agent.schemas import TrustNamespace
from app.ingestion.capability_facts import (
    delete_facts_for_source,
    extract_facts_from_chunks,
    upsert_facts,
)
from app.ingestion.chunking import build_chunk_records, chunk_parsed_pdf
from app.ingestion.manifest import ManifestResult, persist_manifest
from app.ingestion.pdf_parser import parse_pdf
from app.retrieval.lexical_store import (
    delete_chunks_for_source,
    get_document_hash_for_source,
    upsert_chunks,
)
from app.retrieval.vector_store import delete_vectors_for_source, embed_texts, upsert_vectors

logger = logging.getLogger(__name__)


@dataclass
class IndexReport:
    files_seen: int = 0
    files_reindexed: int = 0
    files_unchanged: int = 0
    files_failed: int = 0
    total_pages: int = 0
    total_chunks: int = 0
    scanned_pages_skipped: int = 0
    failed_files: list[str] = field(default_factory=list)


def reindex_manuals(conn: sqlite3.Connection, embedder: TextEmbedding, manifest: ManifestResult) -> IndexReport:
    report = IndexReport()
    persist_manifest(conn, manifest)

    for entry in manifest.manuals:
        report.files_seen += 1
        if entry.ingestion_status != "found" or not entry.absolute_path:
            report.files_failed += 1
            report.failed_files.append(entry.canonical_filename)
            continue

        existing_hash = get_document_hash_for_source(conn, entry.canonical_filename)
        if existing_hash == entry.sha256:
            report.files_unchanged += 1
            continue

        try:
            _reindex_one(conn, embedder, entry, report)
            report.files_reindexed += 1
        except Exception:
            logger.exception("Failed to index %s", entry.canonical_filename)
            report.files_failed += 1
            report.failed_files.append(entry.canonical_filename)

    for entry in manifest.background:
        if entry.ingestion_status != "found" or not entry.absolute_path:
            # Optional docs are never required - silently skip rather than
            # counting toward files_failed, which gates nothing here but
            # would misleadingly read like a broken trusted source.
            continue

        report.files_seen += 1
        existing_hash = get_document_hash_for_source(conn, entry.canonical_filename)
        if existing_hash == entry.sha256:
            report.files_unchanged += 1
            continue

        try:
            _reindex_one(conn, embedder, entry, report)
            report.files_reindexed += 1
        except Exception:
            logger.exception("Failed to index optional background doc %s", entry.canonical_filename)
            report.files_failed += 1
            report.failed_files.append(entry.canonical_filename)

    return report


def _reindex_one(conn: sqlite3.Connection, embedder: TextEmbedding, entry, report: IndexReport) -> None:
    old_chunk_ids = delete_chunks_for_source(conn, entry.canonical_filename)
    delete_vectors_for_source(conn, old_chunk_ids)
    delete_facts_for_source(conn, entry.canonical_filename)

    parsed = parse_pdf(entry.absolute_path)
    report.total_pages += parsed.page_count
    report.scanned_pages_skipped += len(parsed.scanned_page_numbers)

    raw_chunks = chunk_parsed_pdf(parsed, entry.canonical_filename)
    records = build_chunk_records(
        raw_chunks,
        source_title=entry.document_title or parsed.title,
        source_version=entry.document_version,
        source_date=entry.document_date,
        document_hash=entry.sha256,
        trust_namespace=TrustNamespace(entry.trust_namespace),
    )
    if not records:
        logger.warning("%s produced zero chunks after parsing", entry.canonical_filename)
        return

    upsert_chunks(conn, records)
    vectors = embed_texts(embedder, [r["chunk_text"] for r in records])
    upsert_vectors(conn, [r["chunk_id"] for r in records], vectors)
    report.total_chunks += len(records)

    facts = extract_facts_from_chunks(entry.canonical_filename, records)
    upsert_facts(conn, facts)

    logger.info(
        "Indexed %s: %d pages, %d chunks (%d scanned pages skipped)",
        entry.canonical_filename,
        parsed.page_count,
        len(records),
        len(parsed.scanned_page_numbers),
    )
