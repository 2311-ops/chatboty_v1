"""Local embeddings (fastembed, ONNX/CPU - no paid embedding API) and the
sqlite-vec backed persistent vector index."""

import sqlite3
import threading

import numpy as np
from fastembed import TextEmbedding

from app.persistence.database import EMBEDDING_DIM

_EMBEDDING_MODEL_NAME = "BAAI/bge-small-en-v1.5"

_model_lock = threading.Lock()
_model: TextEmbedding | None = None


def get_embedder(cache_dir: str) -> TextEmbedding:
    """Process-wide singleton embedder - loading the ONNX model is not free."""
    global _model
    with _model_lock:
        if _model is None:
            _model = TextEmbedding(model_name=_EMBEDDING_MODEL_NAME, cache_dir=cache_dir)
        return _model


def embed_texts(embedder: TextEmbedding, texts: list[str]) -> list[np.ndarray]:
    """Returns L2-normalized float32 vectors - normalizing lets plain L2
    distance in sqlite-vec rank the same as cosine similarity."""
    vectors = []
    for vec in embedder.embed(texts):
        vec = np.asarray(vec, dtype=np.float32)
        norm = np.linalg.norm(vec)
        if norm > 0:
            vec = vec / norm
        vectors.append(vec)
    return vectors


def upsert_vectors(conn: sqlite3.Connection, chunk_ids: list[str], vectors: list[np.ndarray]) -> None:
    with conn:
        for chunk_id, vec in zip(chunk_ids, vectors, strict=True):
            if vec.shape[0] != EMBEDDING_DIM:
                raise ValueError(f"Expected embedding dim {EMBEDDING_DIM}, got {vec.shape[0]}")
            conn.execute("DELETE FROM chunks_vec WHERE chunk_id = ?", (chunk_id,))
            conn.execute(
                "INSERT INTO chunks_vec(chunk_id, embedding) VALUES (?, ?)",
                (chunk_id, vec.tobytes()),
            )


def delete_vectors_for_source(conn: sqlite3.Connection, chunk_ids: list[str]) -> None:
    if not chunk_ids:
        return
    with conn:
        conn.executemany("DELETE FROM chunks_vec WHERE chunk_id = ?", [(c,) for c in chunk_ids])


def vector_search(
    conn: sqlite3.Connection,
    query_vector: np.ndarray,
    top_k: int,
    allowed_chunk_ids: set[str] | None = None,
) -> list[tuple[str, float]]:
    """Returns [(chunk_id, similarity_score)], higher is better. sqlite-vec
    returns squared L2 distance on normalized vectors; convert to a
    0-1-ish similarity via 1 - distance/2 (exact for unit vectors)."""
    k = top_k if allowed_chunk_ids is None else max(top_k * 4, top_k)
    rows = conn.execute(
        "SELECT chunk_id, distance FROM chunks_vec WHERE embedding MATCH ? AND k = ? ORDER BY distance",
        (query_vector.astype(np.float32).tobytes(), k),
    ).fetchall()
    results = []
    for row in rows:
        if allowed_chunk_ids is not None and row["chunk_id"] not in allowed_chunk_ids:
            continue
        similarity = max(0.0, 1.0 - (row["distance"] / 2.0))
        results.append((row["chunk_id"], similarity))
        if len(results) >= top_k:
            break
    return results
