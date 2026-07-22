"""Hybrid lexical + semantic retrieval via reciprocal rank fusion (RRF).

Trust-namespace filtering is enforced here so a caller cannot accidentally
retrieve customer-job content when asking for trusted product knowledge, or
vice versa.
"""

import sqlite3
from dataclasses import dataclass

from fastembed import TextEmbedding

from app.retrieval.lexical_store import lexical_search
from app.retrieval.vector_store import embed_texts, vector_search

_RRF_K = 60


@dataclass
class RetrievedChunk:
    chunk_id: str
    source_file: str
    source_title: str | None
    source_version: str | None
    page_number: int | None
    section_heading: str | None
    subsection_heading: str | None
    chunk_text: str
    trust_namespace: str
    document_version: str | None
    score: float


def _fetch_chunk_rows(conn: sqlite3.Connection, chunk_ids: list[str]) -> dict[str, sqlite3.Row]:
    if not chunk_ids:
        return {}
    placeholders = ",".join("?" for _ in chunk_ids)
    rows = conn.execute(f"SELECT * FROM knowledge_chunks WHERE chunk_id IN ({placeholders})", chunk_ids).fetchall()
    return {row["chunk_id"]: row for row in rows}


def hybrid_search(
    conn: sqlite3.Connection,
    embedder: TextEmbedding,
    query: str,
    top_k: int,
    trust_namespaces: list[str],
    min_score: float | None = None,
) -> list[RetrievedChunk]:
    lexical_hits = lexical_search(conn, query, top_k=top_k * 3, trust_namespaces=trust_namespaces)
    [query_vec] = embed_texts(embedder, [query])
    vector_hits = vector_search(conn, query_vec, top_k=top_k * 3)

    # RRF fusion over each list's rank (not raw score, which isn't comparable
    # across a BM25 score and a cosine-derived similarity).
    fused: dict[str, float] = {}
    for rank, (chunk_id, _score) in enumerate(lexical_hits):
        fused[chunk_id] = fused.get(chunk_id, 0.0) + 1.0 / (_RRF_K + rank + 1)
    for rank, (chunk_id, _score) in enumerate(vector_hits):
        fused[chunk_id] = fused.get(chunk_id, 0.0) + 1.0 / (_RRF_K + rank + 1)

    ordered = sorted(fused.items(), key=lambda kv: kv[1], reverse=True)
    rows = _fetch_chunk_rows(conn, [chunk_id for chunk_id, _ in ordered])

    results: list[RetrievedChunk] = []
    for chunk_id, fused_score in ordered:
        row = rows.get(chunk_id)
        if row is None:
            continue
        if row["trust_namespace"] not in trust_namespaces:
            continue
        # Normalize RRF score (max possible ~= 2/(k+1)) to a 0-1-ish range for readability.
        normalized = min(1.0, fused_score / (2.0 / (_RRF_K + 1)))
        if min_score is not None and normalized < min_score:
            continue
        results.append(
            RetrievedChunk(
                chunk_id=chunk_id,
                source_file=row["source_file"],
                source_title=row["source_title"],
                source_version=row["source_version"],
                page_number=row["page_number"],
                section_heading=row["section_heading"],
                subsection_heading=row["subsection_heading"],
                chunk_text=row["chunk_text"],
                trust_namespace=row["trust_namespace"],
                document_version=row["source_version"],
                score=normalized,
            )
        )
        if len(results) >= top_k:
            break
    return results
