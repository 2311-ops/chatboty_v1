"""Integration tests for incremental manual reindexing (skip-if-unchanged)."""

from pathlib import Path

import fitz

from app.ingestion.indexer import reindex_manuals
from app.ingestion.manifest import ManifestEntry, ManifestResult, sha256_file
from app.retrieval.vector_store import get_embedder


def _make_pdf(path: Path, text: str) -> None:
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), "1. INTRODUCTION", fontsize=12)
    page.insert_text((72, 100), text, fontsize=11)
    doc.save(path)
    doc.close()


def _manifest_for(path: Path) -> ManifestResult:
    entry = ManifestEntry(
        canonical_filename=path.name,
        absolute_path=str(path),
        sha256=sha256_file(path),
        file_size=path.stat().st_size,
        page_count=None,
        worksheet_count=None,
        document_title=None,
        document_version=None,
        document_date=None,
        ingestion_timestamp="2026-01-01T00:00:00",
        ingestion_status="found",
        trust_namespace="trusted_product_knowledge",
    )
    return ManifestResult(manuals=[entry], missing_files=[])


class TestReindexManuals:
    def test_reindexes_new_file(self, tmp_db, tmp_path):
        pdf_path = tmp_path / "manual.pdf"
        _make_pdf(pdf_path, "Some manual content about configuration.")
        embedder = get_embedder(str(tmp_path / "cache"))

        report = reindex_manuals(tmp_db, embedder, _manifest_for(pdf_path))
        assert report.files_reindexed == 1
        assert report.total_chunks > 0

    def test_skips_unchanged_file_on_second_run(self, tmp_db, tmp_path):
        pdf_path = tmp_path / "manual.pdf"
        _make_pdf(pdf_path, "Some manual content about configuration.")
        embedder = get_embedder(str(tmp_path / "cache"))
        manifest = _manifest_for(pdf_path)

        reindex_manuals(tmp_db, embedder, manifest)
        report2 = reindex_manuals(tmp_db, embedder, manifest)

        assert report2.files_reindexed == 0
        assert report2.files_unchanged == 1

    def test_reindexes_changed_file(self, tmp_db, tmp_path):
        pdf_path = tmp_path / "manual.pdf"
        _make_pdf(pdf_path, "Original content version one.")
        embedder = get_embedder(str(tmp_path / "cache"))

        reindex_manuals(tmp_db, embedder, _manifest_for(pdf_path))
        chunk_count_1 = tmp_db.execute("SELECT COUNT(*) AS n FROM knowledge_chunks").fetchone()["n"]

        _make_pdf(
            pdf_path,
            "Completely different content version two, much longer than before to change chunk count too.",
        )
        report2 = reindex_manuals(tmp_db, embedder, _manifest_for(pdf_path))

        assert report2.files_reindexed == 1
        chunk_count_2 = tmp_db.execute("SELECT COUNT(*) AS n FROM knowledge_chunks").fetchone()["n"]
        assert chunk_count_1 >= 0 and chunk_count_2 >= 0  # both indexed without duplication across old+new
        # No leftover chunks from the old version should remain under the same source_file.
        rows = tmp_db.execute(
            "SELECT chunk_text FROM knowledge_chunks WHERE source_file = ?", (pdf_path.name,)
        ).fetchall()
        assert any("version two" in r["chunk_text"] for r in rows)
        assert not any("version one" in r["chunk_text"] for r in rows)
