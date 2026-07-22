"""Unit tests for source-manifest hashing and readiness logic.

Uses ManifestEntry/ManifestResult directly (rather than build_manifest's real
filesystem + fallback search) so these tests are isolated from whatever
private_assets happen to exist on the machine running them.
"""

from app.ingestion.manifest import ManifestEntry, ManifestResult, sha256_file


class TestSha256File:
    def test_computes_known_hash(self, tmp_path):
        path = tmp_path / "sample.txt"
        path.write_bytes(b"hello world")
        # Precomputed SHA-256 of b"hello world".
        assert sha256_file(path) == "b94d27b9934d3e08a52e52d7da7dabfac484efe37a5380ee9088f7ace2efcde9"

    def test_different_content_different_hash(self, tmp_path):
        a = tmp_path / "a.txt"
        b = tmp_path / "b.txt"
        a.write_bytes(b"content A")
        b.write_bytes(b"content B")
        assert sha256_file(a) != sha256_file(b)


def _entry(name: str, status: str = "found", sha: str = "abc") -> ManifestEntry:
    return ManifestEntry(
        canonical_filename=name,
        absolute_path=f"/x/{name}" if status == "found" else None,
        sha256=sha if status == "found" else None,
        file_size=100,
        page_count=10,
        worksheet_count=None,
        document_title=None,
        document_version=None,
        document_date=None,
        ingestion_timestamp="2026-01-01T00:00:00",
        ingestion_status=status,
        trust_namespace="trusted_product_knowledge",
    )


class TestManifestResult:
    def test_knowledge_ready_when_all_manuals_found(self):
        result = ManifestResult(manuals=[_entry("a.pdf"), _entry("b.pdf")], missing_files=[])
        assert result.knowledge_ready is True

    def test_not_ready_when_any_manual_missing(self):
        result = ManifestResult(
            manuals=[_entry("a.pdf"), _entry("b.pdf", status="missing")],
            missing_files=["b.pdf"],
        )
        assert result.knowledge_ready is False

    def test_manifest_version_changes_with_hash(self):
        v1 = ManifestResult(manuals=[_entry("a.pdf", sha="hash1")]).manifest_version
        v2 = ManifestResult(manuals=[_entry("a.pdf", sha="hash2")]).manifest_version
        assert v1 != v2

    def test_manifest_version_stable_for_same_hashes(self):
        v1 = ManifestResult(manuals=[_entry("a.pdf", sha="hash1"), _entry("b.pdf", sha="hash2")]).manifest_version
        v2 = ManifestResult(manuals=[_entry("b.pdf", sha="hash2"), _entry("a.pdf", sha="hash1")]).manifest_version
        assert v1 == v2  # order-independent
