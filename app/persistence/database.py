"""Persistent SQLite storage: source manifest, knowledge chunks (lexical FTS5 +
sqlite-vec vector index), capability facts, jobs, and requirement assessments.

One SQLite file (`data/compliance.db`) backs all of the above. LangGraph
checkpoints live in a separate file (see app/persistence/checkpoints.py) to
keep schemas independent.
"""

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import sqlite_vec

EMBEDDING_DIM = 384  # BAAI/bge-small-en-v1.5

_SCHEMA = """
CREATE TABLE IF NOT EXISTS source_manifest (
    canonical_filename TEXT PRIMARY KEY,
    absolute_path TEXT,
    sha256 TEXT,
    file_size INTEGER,
    page_count INTEGER,
    worksheet_count INTEGER,
    document_title TEXT,
    document_version TEXT,
    document_date TEXT,
    ingestion_timestamp TEXT,
    ingestion_status TEXT NOT NULL,
    trust_namespace TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS knowledge_chunks (
    chunk_id TEXT PRIMARY KEY,
    source_file TEXT NOT NULL,
    source_title TEXT,
    source_version TEXT,
    source_date TEXT,
    page_number INTEGER,
    printed_page_label TEXT,
    section_heading TEXT,
    subsection_heading TEXT,
    chunk_text TEXT NOT NULL,
    chunk_hash TEXT NOT NULL,
    document_hash TEXT NOT NULL,
    trust_namespace TEXT NOT NULL,
    ingestion_timestamp TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_chunks_source_file ON knowledge_chunks(source_file);
CREATE INDEX IF NOT EXISTS idx_chunks_document_hash ON knowledge_chunks(document_hash);

CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    chunk_id UNINDEXED,
    chunk_text
);

CREATE TABLE IF NOT EXISTS capability_facts (
    fact_id TEXT PRIMARY KEY,
    product_family TEXT,
    module_name TEXT,
    capability_name TEXT,
    capability_description TEXT,
    supported_conditions TEXT,
    limitations TEXT,
    configuration_dependencies TEXT,
    integration_dependencies TEXT,
    deployment_dependencies TEXT,
    evidence_references TEXT,
    source_version TEXT,
    verification_status TEXT NOT NULL,
    approved_by TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS jobs (
    job_id TEXT PRIMARY KEY,
    customer_name TEXT NOT NULL,
    project_name TEXT NOT NULL,
    tender_reference TEXT,
    source_filename TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    started_at TEXT,
    completed_at TEXT,
    knowledge_manifest_version TEXT,
    model_name TEXT,
    prompt_version TEXT,
    output_xlsx TEXT,
    output_pdf TEXT,
    summary_counts TEXT,
    error_message TEXT
);

CREATE TABLE IF NOT EXISTS requirement_assessments (
    job_id TEXT NOT NULL,
    requirement_id TEXT NOT NULL,
    sequence_number INTEGER,
    original_text TEXT,
    final_status TEXT,
    customer_comment TEXT,
    requirement_category TEXT NOT NULL DEFAULT 'software',
    atomic_assessments TEXT,
    evidence TEXT,
    confidence REAL,
    reviewer_flags TEXT,
    prompt_version TEXT,
    knowledge_manifest_version TEXT,
    PRIMARY KEY (job_id, requirement_id)
);
"""


def _ensure_requirement_category_column(conn: sqlite3.Connection) -> None:
    """CREATE TABLE IF NOT EXISTS does not alter a table that already exists
    on disk from before this column was added - add it explicitly for
    databases created by an older version of this schema."""
    columns = {row[1] for row in conn.execute("PRAGMA table_info(requirement_assessments)")}
    if "requirement_category" not in columns:
        conn.execute(
            "ALTER TABLE requirement_assessments ADD COLUMN requirement_category "
            "TEXT NOT NULL DEFAULT 'software'"
        )


def _load_vec_extension(conn: sqlite3.Connection) -> None:
    conn.enable_load_extension(True)
    sqlite_vec.load(conn)
    conn.enable_load_extension(False)


def connect(db_path: Path) -> sqlite3.Connection:
    """Open a connection with sqlite-vec loaded, WAL mode, and the schema ensured."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    _load_vec_extension(conn)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(_SCHEMA)
    _ensure_requirement_category_column(conn)
    conn.execute(
        f"CREATE VIRTUAL TABLE IF NOT EXISTS chunks_vec USING "
        f"vec0(chunk_id TEXT PRIMARY KEY, embedding FLOAT[{EMBEDDING_DIM}])"
    )
    conn.commit()
    return conn


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def dumps(value) -> str:
    return json.dumps(value, default=str)


def loads(value: str | None):
    if value is None:
        return None
    return json.loads(value)
