"""Typed LangGraph state for the compliance workflow.

Pydantic models are stored as plain dicts in state (via model_dump/model_validate
at each node boundary) so the state round-trips cleanly through the SQLite
checkpointer's JSON-based serde.
"""

from typing import Any, TypedDict


class ComplianceState(TypedDict, total=False):
    job_id: str
    customer_name: str
    project_name: str
    tender_reference: str | None
    source_path: str
    source_filename: str
    output_language: str

    knowledge_ready: bool
    knowledge_manifest_version: str

    requirements: list[dict[str, Any]]
    assessments: list[dict[str, Any]]
    extraction_warning: str | None

    output_xlsx: str | None
    output_pdf: str | None
    pdf_validation: dict[str, Any] | None

    status: str
    error_message: str | None
    reject_reason: str | None
