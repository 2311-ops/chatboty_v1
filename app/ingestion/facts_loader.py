"""Loads approved_facts/*.yaml (company commitments, architecture facts) into
the knowledge index under the appropriate trust namespace.

These files start empty and are meant to be populated and approved by a
business owner - see the schema comments in each YAML file. An empty or
missing file is not an error; it simply means commitment-dependent
requirements correctly find no evidence.
"""

import hashlib
import logging
from datetime import UTC, datetime
from pathlib import Path

import yaml

from app.agent.schemas import TrustNamespace
from app.retrieval.lexical_store import (
    delete_chunks_for_source,
    get_document_hash_for_source,
    upsert_chunks,
)
from app.retrieval.vector_store import delete_vectors_for_source, embed_texts, upsert_vectors

logger = logging.getLogger(__name__)

_FACT_FILES: tuple[tuple[str, str, TrustNamespace], ...] = (
    ("company_commitments.yaml", "commitments", TrustNamespace.APPROVED_COMPANY_COMMITMENTS),
    ("architecture_facts.yaml", "facts", TrustNamespace.TRUSTED_PRODUCT_KNOWLEDGE),
)


def _file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def reindex_approved_facts(conn, embedder, approved_facts_dir: Path) -> dict:
    report = {"files_seen": 0, "files_reindexed": 0, "entries_indexed": 0}
    for filename, list_key, namespace in _FACT_FILES:
        path = approved_facts_dir / filename
        if not path.is_file():
            logger.info("Approved-facts file not found (optional): %s", path)
            continue
        report["files_seen"] += 1
        doc_hash = _file_hash(path)
        source_tag = f"approved_facts/{filename}"
        if get_document_hash_for_source(conn, source_tag) == doc_hash:
            continue

        old_ids = delete_chunks_for_source(conn, source_tag)
        delete_vectors_for_source(conn, old_ids)

        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        entries = data.get(list_key) or []
        if not entries:
            logger.info("%s has no entries yet (not yet approved)", filename)
            continue

        now = datetime.now(UTC).isoformat()
        records = []
        for i, entry in enumerate(entries):
            text = f"{entry.get('title', '')}: {entry.get('description', '')}".strip()
            if not text:
                continue
            chunk_id = f"{doc_hash[:12]}-fact-{i:04d}"
            records.append(
                {
                    "chunk_id": chunk_id,
                    "source_file": source_tag,
                    "source_title": entry.get("title"),
                    "source_version": None,
                    "source_date": entry.get("approved_date"),
                    "page_number": None,
                    "printed_page_label": None,
                    "section_heading": entry.get("category") or "approved fact",
                    "subsection_heading": entry.get("source_reference"),
                    "chunk_text": text,
                    "chunk_hash": hashlib.sha256(text.encode()).hexdigest(),
                    "document_hash": doc_hash,
                    "trust_namespace": namespace.value,
                    "ingestion_timestamp": now,
                }
            )
        if records:
            upsert_chunks(conn, records)
            vectors = embed_texts(embedder, [r["chunk_text"] for r in records])
            upsert_vectors(conn, [r["chunk_id"] for r in records], vectors)
            report["files_reindexed"] += 1
            report["entries_indexed"] += len(records)

    return report
