"""Trusted source manifest: discovery, hashing, and readiness tracking.

Never silently continues when a required trusted document is missing - callers
must check `ManifestResult.knowledge_ready` and `missing_files` before trusting
any YES decision.
"""

import hashlib
import logging
import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import fitz  # PyMuPDF
import openpyxl

from app.agent.schemas import TrustNamespace
from app.config import Settings

logger = logging.getLogger(__name__)

# Canonical trusted manuals this application requires before any YES decision
# is permitted. Filenames match section 2 of the specification exactly.
REQUIRED_MANUALS: tuple[str, ...] = (
    "Symbiot_Configurator.pdf",
    "Symbiot_Dashboards.pdf",
    "Symbiot_DataMaster.pdf",
    "Symbiot_DeviceState_Management.pdf",
    "Symbiot_HES Operator_features.pdf",
    "Symbiot_Management_Plugin.pdf",
    "Symbiot_MeterConfigurator_Plugin.pdf",
    "Symbiot_Reader.pdf",
    "Symbiot_Reporter.pdf",
    "Symbiot_Scheduler.pdf",
)

REQUIRED_TEMPLATE = "Ethiopia tender.xlsx"
REQUIRED_REFERENCE_INPUT = "3. REQUEST FOR PROPOSAL FOR Electriacl consumtion.pdf"

# Supplementary vendor/company context (e.g. public portfolio research), not
# manufacturer manuals. Indexed under TrustNamespace.COMPANY_BACKGROUND for
# retrieval when present, but - unlike REQUIRED_MANUALS - never added to
# missing_files: their absence must never block knowledge_ready.
OPTIONAL_BACKGROUND_DOCS: tuple[str, ...] = ("Iskraemeco_Company_Portfolio.pdf",)

# Fallback search roots, in addition to the configured private_assets subfolders,
# per the specification's file-discovery requirement.
_FALLBACK_SEARCH_ROOTS = (
    ".",
    "..",
    "./private_assets",
    "./assets",
    "./knowledge",
    "./templates",
    "/workspace",
    "/app",
    "/mnt/data",
)


@dataclass
class ManifestEntry:
    canonical_filename: str
    absolute_path: str | None
    sha256: str | None
    file_size: int | None
    page_count: int | None
    worksheet_count: int | None
    document_title: str | None
    document_version: str | None
    document_date: str | None
    ingestion_timestamp: str
    ingestion_status: str  # "found" | "missing" | "error"
    trust_namespace: str


@dataclass
class ManifestResult:
    manuals: list[ManifestEntry] = field(default_factory=list)
    background: list[ManifestEntry] = field(default_factory=list)
    template: ManifestEntry | None = None
    reference_input: ManifestEntry | None = None
    missing_files: list[str] = field(default_factory=list)

    @property
    def knowledge_ready(self) -> bool:
        """True only when every mandatory manual was found - never claim
        readiness with partial trusted knowledge."""
        return len(self.missing_files) == 0 and all(m.ingestion_status == "found" for m in self.manuals)

    @property
    def manifest_version(self) -> str:
        """A stable version string derived from the combined manual hashes -
        changes whenever any trusted manual changes."""
        combined = "|".join(sorted(m.sha256 or "" for m in self.manuals))
        return hashlib.sha256(combined.encode()).hexdigest()[:16]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _pdf_metadata(path: Path) -> tuple[int | None, str | None, str | None, str | None]:
    try:
        with fitz.open(path) as doc:
            meta = doc.metadata or {}
            title = meta.get("title") or None
            date = meta.get("modDate") or meta.get("creationDate") or None
            return doc.page_count, title, None, date
    except Exception:
        logger.exception("Failed to read PDF metadata for %s", path)
        return None, None, None, None


def _xlsx_metadata(path: Path) -> tuple[int | None, str | None]:
    try:
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        count = len(wb.sheetnames)
        wb.close()
        return count, None
    except Exception:
        logger.exception("Failed to read XLSX metadata for %s", path)
        return None, None


def _find_file(canonical_name: str, primary_dir: Path) -> Path | None:
    """Look in the configured primary directory first, then fall back to a
    recursive search across the locations named in the specification."""
    direct = primary_dir / canonical_name
    if direct.is_file():
        return direct

    for root_str in _FALLBACK_SEARCH_ROOTS:
        root = Path(root_str)
        if not root.is_dir():
            continue
        for candidate in root.rglob(canonical_name):
            if candidate.is_file():
                return candidate
    return None


def _build_entry(canonical_name: str, primary_dir: Path, trust_namespace: str) -> ManifestEntry:
    now = datetime.now(UTC).isoformat()
    found = _find_file(canonical_name, primary_dir)
    if found is None:
        return ManifestEntry(
            canonical_filename=canonical_name,
            absolute_path=None,
            sha256=None,
            file_size=None,
            page_count=None,
            worksheet_count=None,
            document_title=None,
            document_version=None,
            document_date=None,
            ingestion_timestamp=now,
            ingestion_status="missing",
            trust_namespace=trust_namespace,
        )

    try:
        digest = sha256_file(found)
        size = found.stat().st_size
        page_count = worksheet_count = None
        title = date = None
        if found.suffix.lower() == ".pdf":
            page_count, title, _version, date = _pdf_metadata(found)
        elif found.suffix.lower() in (".xlsx", ".xlsm"):
            worksheet_count, title = _xlsx_metadata(found)
        return ManifestEntry(
            canonical_filename=canonical_name,
            absolute_path=str(found.resolve()),
            sha256=digest,
            file_size=size,
            page_count=page_count,
            worksheet_count=worksheet_count,
            document_title=title,
            document_version=None,
            document_date=date,
            ingestion_timestamp=now,
            ingestion_status="found",
            trust_namespace=trust_namespace,
        )
    except Exception:
        logger.exception("Failed to register source file %s", canonical_name)
        return ManifestEntry(
            canonical_filename=canonical_name,
            absolute_path=str(found),
            sha256=None,
            file_size=None,
            page_count=None,
            worksheet_count=None,
            document_title=None,
            document_version=None,
            document_date=None,
            ingestion_timestamp=now,
            ingestion_status="error",
            trust_namespace=trust_namespace,
        )


def build_manifest(settings: Settings) -> ManifestResult:
    """Discover and hash every required trusted source. Never raises for a
    missing file - callers must check `knowledge_ready` / `missing_files`."""
    result = ManifestResult()

    for name in REQUIRED_MANUALS:
        entry = _build_entry(name, settings.knowledge_dir, TrustNamespace.TRUSTED_PRODUCT_KNOWLEDGE)
        result.manuals.append(entry)
        if entry.ingestion_status != "found":
            result.missing_files.append(name)
            logger.warning("Missing trusted manual: %s", name)

    for name in OPTIONAL_BACKGROUND_DOCS:
        entry = _build_entry(name, settings.knowledge_dir, TrustNamespace.COMPANY_BACKGROUND)
        result.background.append(entry)
        if entry.ingestion_status != "found":
            logger.info("Optional background doc not found (not required): %s", name)

    result.template = _build_entry(REQUIRED_TEMPLATE, settings.template_path.parent, "template")
    if result.template.ingestion_status != "found":
        result.missing_files.append(REQUIRED_TEMPLATE)
        logger.warning("Missing canonical template: %s", REQUIRED_TEMPLATE)

    result.reference_input = _build_entry(
        REQUIRED_REFERENCE_INPUT, settings.reference_inputs_dir, "reference_input"
    )
    # The reference input is used only for the acceptance test, not for
    # runtime readiness, so it is not added to missing_files.

    return result


def persist_manifest(conn: sqlite3.Connection, result: ManifestResult) -> None:
    rows = list(result.manuals) + list(result.background)
    if result.template:
        rows.append(result.template)
    if result.reference_input:
        rows.append(result.reference_input)

    with conn:
        for entry in rows:
            conn.execute(
                """
                INSERT INTO source_manifest (
                    canonical_filename, absolute_path, sha256, file_size, page_count,
                    worksheet_count, document_title, document_version, document_date,
                    ingestion_timestamp, ingestion_status, trust_namespace
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(canonical_filename) DO UPDATE SET
                    absolute_path=excluded.absolute_path,
                    sha256=excluded.sha256,
                    file_size=excluded.file_size,
                    page_count=excluded.page_count,
                    worksheet_count=excluded.worksheet_count,
                    document_title=excluded.document_title,
                    document_version=excluded.document_version,
                    document_date=excluded.document_date,
                    ingestion_timestamp=excluded.ingestion_timestamp,
                    ingestion_status=excluded.ingestion_status,
                    trust_namespace=excluded.trust_namespace
                """,
                (
                    entry.canonical_filename,
                    entry.absolute_path,
                    entry.sha256,
                    entry.file_size,
                    entry.page_count,
                    entry.worksheet_count,
                    entry.document_title,
                    entry.document_version,
                    entry.document_date,
                    entry.ingestion_timestamp,
                    entry.ingestion_status,
                    entry.trust_namespace,
                ),
            )
