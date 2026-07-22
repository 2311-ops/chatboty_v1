"""Shared pytest fixtures."""

import sqlite3
from pathlib import Path

import pytest

from app.persistence import database


@pytest.fixture
def tmp_db(tmp_path: Path) -> sqlite3.Connection:
    conn = database.connect(tmp_path / "test.db")
    yield conn
    conn.close()


@pytest.fixture
def sample_evidence():
    from app.agent.schemas import EvidenceReference, TrustNamespace

    return EvidenceReference(
        source_file="Symbiot_Reporter.pdf",
        page_number=41,
        section="4.2",
        excerpt="The Reporter module supports scheduled and on-demand PDF/XLSX export.",
        relevance_score=0.9,
        trust_namespace=TrustNamespace.TRUSTED_PRODUCT_KNOWLEDGE,
        document_version=None,
    )
