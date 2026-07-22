"""Persistent lexical (BM25/FTS5) search over knowledge chunks."""

import sqlite3


def upsert_chunks(conn: sqlite3.Connection, records: list[dict]) -> None:
    with conn:
        for r in records:
            conn.execute(
                """
                INSERT INTO knowledge_chunks (
                    chunk_id, source_file, source_title, source_version, source_date,
                    page_number, printed_page_label, section_heading, subsection_heading,
                    chunk_text, chunk_hash, document_hash, trust_namespace, ingestion_timestamp
                ) VALUES (:chunk_id, :source_file, :source_title, :source_version, :source_date,
                    :page_number, :printed_page_label, :section_heading, :subsection_heading,
                    :chunk_text, :chunk_hash, :document_hash, :trust_namespace, :ingestion_timestamp)
                ON CONFLICT(chunk_id) DO UPDATE SET
                    chunk_text=excluded.chunk_text,
                    chunk_hash=excluded.chunk_hash
                """,
                r,
            )
            conn.execute(
                "INSERT INTO chunks_fts(chunk_id, chunk_text) VALUES (?, ?)",
                (r["chunk_id"], r["chunk_text"]),
            )


def delete_chunks_for_source(conn: sqlite3.Connection, source_file: str) -> list[str]:
    """Deletes all chunks for a source file (used before reindexing a changed
    document) and returns the deleted chunk_ids so the vector store can be
    kept in sync."""
    rows = conn.execute("SELECT chunk_id FROM knowledge_chunks WHERE source_file = ?", (source_file,)).fetchall()
    chunk_ids = [row["chunk_id"] for row in rows]
    with conn:
        conn.execute("DELETE FROM knowledge_chunks WHERE source_file = ?", (source_file,))
        conn.executemany("DELETE FROM chunks_fts WHERE chunk_id = ?", [(c,) for c in chunk_ids])
    return chunk_ids


def get_document_hash_for_source(conn: sqlite3.Connection, source_file: str) -> str | None:
    row = conn.execute(
        "SELECT document_hash FROM knowledge_chunks WHERE source_file = ? LIMIT 1", (source_file,)
    ).fetchone()
    return row["document_hash"] if row else None


def _escape_fts_query(query: str) -> str:
    """FTS5 has query syntax (AND/OR/NOT, quotes, etc.) - wrap each term in
    double quotes so arbitrary customer-derived text is treated as a plain
    phrase search, never as FTS operators."""
    terms = [t for t in query.replace('"', " ").split() if t]
    if not terms:
        return '""'
    return " ".join(f'"{t}"' for t in terms[:32])


def lexical_search(
    conn: sqlite3.Connection,
    query: str,
    top_k: int,
    trust_namespaces: list[str] | None = None,
) -> list[tuple[str, float]]:
    """Returns [(chunk_id, bm25_score)] - lower FTS5 bm25() is better, so we
    negate it to make higher-is-better consistent with vector_search."""
    fts_query = _escape_fts_query(query)
    namespace_filter = ""
    params: list = [fts_query]
    if trust_namespaces:
        placeholders = ",".join("?" for _ in trust_namespaces)
        namespace_filter = f"AND kc.trust_namespace IN ({placeholders})"
        params.extend(trust_namespaces)
    params.append(top_k)

    rows = conn.execute(
        f"""
        SELECT f.chunk_id AS chunk_id, bm25(chunks_fts) AS score
        FROM chunks_fts f
        JOIN knowledge_chunks kc ON kc.chunk_id = f.chunk_id
        WHERE chunks_fts MATCH ? {namespace_filter}
        ORDER BY score
        LIMIT ?
        """,
        params,
    ).fetchall()
    return [(row["chunk_id"], -row["score"]) for row in rows]
