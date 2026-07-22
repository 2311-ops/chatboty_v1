"""Integration tests for hybrid lexical+vector retrieval against a real
(temporary) SQLite database - uses the real local embedding model, since
mocking embeddings would defeat the point of testing retrieval ranking."""

from datetime import UTC, datetime

from app.agent.schemas import TrustNamespace
from app.retrieval.hybrid_search import hybrid_search
from app.retrieval.lexical_store import upsert_chunks
from app.retrieval.vector_store import embed_texts, get_embedder, upsert_vectors


def _record(chunk_id: str, text: str, namespace: str, source_file: str = "manual.pdf") -> dict:
    return {
        "chunk_id": chunk_id,
        "source_file": source_file,
        "source_title": None,
        "source_version": None,
        "source_date": None,
        "page_number": 5,
        "printed_page_label": "5",
        "section_heading": "Security",
        "subsection_heading": None,
        "chunk_text": text,
        "chunk_hash": f"hash-{chunk_id}",
        "document_hash": "doc-hash",
        "trust_namespace": namespace,
        "ingestion_timestamp": datetime.now(UTC).isoformat(),
    }


def _seed(conn, embedder, records):
    upsert_chunks(conn, records)
    vectors = embed_texts(embedder, [r["chunk_text"] for r in records])
    upsert_vectors(conn, [r["chunk_id"] for r in records], vectors)


class TestHybridSearch:
    def test_ranks_relevant_chunk_first(self, tmp_db, tmp_path):
        embedder = get_embedder(str(tmp_path / "fastembed_cache"))
        records = [
            _record(
                "c1",
                "The Management module provides role-based access control (RBAC) with configurable "
                "policies per user.",
                TrustNamespace.TRUSTED_PRODUCT_KNOWLEDGE.value,
            ),
            _record(
                "c2",
                "The Reporter module can export invoices to PDF and XLSX.",
                TrustNamespace.TRUSTED_PRODUCT_KNOWLEDGE.value,
            ),
            _record(
                "c3",
                "The Dashboards module renders real-time consumption charts.",
                TrustNamespace.TRUSTED_PRODUCT_KNOWLEDGE.value,
            ),
        ]
        _seed(tmp_db, embedder, records)

        results = hybrid_search(
            tmp_db,
            embedder,
            "role-based access control RBAC",
            top_k=3,
            trust_namespaces=[TrustNamespace.TRUSTED_PRODUCT_KNOWLEDGE.value],
        )
        assert results
        assert results[0].chunk_id == "c1"

    def test_namespace_filtering_excludes_other_namespaces(self, tmp_db, tmp_path):
        embedder = get_embedder(str(tmp_path / "fastembed_cache"))
        records = [
            _record(
                "t1",
                "Trusted manual content about scheduling.",
                TrustNamespace.TRUSTED_PRODUCT_KNOWLEDGE.value,
            ),
            _record(
                "c1",
                "Customer tender content about scheduling.",
                TrustNamespace.CUSTOMER_JOB_DOCUMENTS.value,
            ),
        ]
        _seed(tmp_db, embedder, records)

        results = hybrid_search(
            tmp_db,
            embedder,
            "scheduling",
            top_k=5,
            trust_namespaces=[TrustNamespace.TRUSTED_PRODUCT_KNOWLEDGE.value],
        )
        chunk_ids = {r.chunk_id for r in results}
        assert "t1" in chunk_ids
        assert "c1" not in chunk_ids

    def test_no_results_for_unrelated_query_returns_empty_or_low_score(self, tmp_db, tmp_path):
        embedder = get_embedder(str(tmp_path / "fastembed_cache"))
        records = [
            _record(
                "c1",
                "The Scheduler module runs meter reads on a cron schedule.",
                TrustNamespace.TRUSTED_PRODUCT_KNOWLEDGE.value,
            )
        ]
        _seed(tmp_db, embedder, records)

        results = hybrid_search(
            tmp_db,
            embedder,
            "quantum encryption teleportation",
            top_k=5,
            trust_namespaces=[TrustNamespace.TRUSTED_PRODUCT_KNOWLEDGE.value],
            min_score=0.9,
        )
        assert results == []
