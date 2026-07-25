"""CRUD for compliance jobs and their per-requirement assessments."""

import sqlite3
from datetime import UTC, datetime

from app.agent.schemas import (
    AtomicAssessment,
    ComplianceJob,
    EvidenceReference,
    RequirementAssessment,
    ReviewerFlag,
    SummaryCounts,
)
from app.persistence.database import dumps, loads


def create_job(conn: sqlite3.Connection, job: ComplianceJob) -> None:
    with conn:
        conn.execute(
            """
            INSERT INTO jobs (
                job_id, customer_name, project_name, tender_reference, source_filename,
                status, created_at, started_at, completed_at, knowledge_manifest_version,
                model_name, prompt_version, output_xlsx, output_pdf, summary_counts, error_message
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                job.job_id,
                job.customer_name,
                job.project_name,
                job.tender_reference,
                job.source_filename,
                job.status.value,
                job.created_at.isoformat(),
                job.started_at.isoformat() if job.started_at else None,
                job.completed_at.isoformat() if job.completed_at else None,
                job.knowledge_manifest_version,
                job.model_name,
                job.prompt_version,
                job.output_xlsx,
                job.output_pdf,
                dumps(job.summary_counts.model_dump()),
                job.error_message,
            ),
        )


def update_job(conn: sqlite3.Connection, job_id: str, **fields) -> None:
    if not fields:
        return
    if "summary_counts" in fields and isinstance(fields["summary_counts"], SummaryCounts):
        fields["summary_counts"] = dumps(fields["summary_counts"].model_dump())
    if "status" in fields and hasattr(fields["status"], "value"):
        fields["status"] = fields["status"].value
    for key in ("started_at", "completed_at"):
        if key in fields and isinstance(fields[key], datetime):
            fields[key] = fields[key].isoformat()

    set_clause = ", ".join(f"{k} = ?" for k in fields)
    with conn:
        conn.execute(f"UPDATE jobs SET {set_clause} WHERE job_id = ?", (*fields.values(), job_id))


def get_job(conn: sqlite3.Connection, job_id: str) -> ComplianceJob | None:
    row = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
    if row is None:
        return None
    data = dict(row)
    data["summary_counts"] = loads(data["summary_counts"]) or {}
    return ComplianceJob.model_validate(data)


def save_requirement_assessments(
    conn: sqlite3.Connection, job_id: str, assessments: list[RequirementAssessment]
) -> None:
    now = datetime.now(UTC).isoformat()
    with conn:
        for i, a in enumerate(assessments):
            conn.execute(
                """
                INSERT INTO requirement_assessments (
                    job_id, requirement_id, sequence_number, original_text, final_status,
                    customer_comment, requirement_category, atomic_assessments, evidence,
                    confidence, reviewer_flags, prompt_version, knowledge_manifest_version
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(job_id, requirement_id) DO UPDATE SET
                    final_status=excluded.final_status,
                    customer_comment=excluded.customer_comment,
                    requirement_category=excluded.requirement_category,
                    atomic_assessments=excluded.atomic_assessments,
                    evidence=excluded.evidence,
                    confidence=excluded.confidence,
                    reviewer_flags=excluded.reviewer_flags
                """,
                (
                    job_id,
                    a.requirement_id,
                    i + 1,
                    a.original_text,
                    a.final_status,
                    a.customer_comment,
                    a.requirement_category,
                    dumps([x.model_dump() for x in a.atomic_assessments]),
                    dumps([x.model_dump() for x in a.evidence]),
                    a.confidence,
                    dumps([x.model_dump() for x in a.reviewer_flags]),
                    a.prompt_version,
                    a.knowledge_manifest_version,
                ),
            )
    _ = now


def get_requirement_assessments(conn: sqlite3.Connection, job_id: str) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM requirement_assessments WHERE job_id = ? ORDER BY sequence_number", (job_id,)
    ).fetchall()
    return [dict(row) for row in rows]


def get_requirement_assessment_models(
    conn: sqlite3.Connection, job_id: str
) -> list[RequirementAssessment]:
    assessments: list[RequirementAssessment] = []
    for row in get_requirement_assessments(conn, job_id):
        assessments.append(
            RequirementAssessment(
                requirement_id=row["requirement_id"],
                original_text=row["original_text"] or "",
                final_status=row["final_status"],
                customer_comment=row["customer_comment"] or "",
                requirement_category=row["requirement_category"] or "software",
                atomic_assessments=[
                    AtomicAssessment.model_validate(item)
                    for item in (loads(row["atomic_assessments"]) or [])
                ],
                evidence=[
                    EvidenceReference.model_validate(item)
                    for item in (loads(row["evidence"]) or [])
                ],
                confidence=row["confidence"] or 0.0,
                reviewer_flags=[
                    ReviewerFlag.model_validate(item)
                    for item in (loads(row["reviewer_flags"]) or [])
                ],
                prompt_version=row["prompt_version"],
                knowledge_manifest_version=row["knowledge_manifest_version"],
            )
        )
    return assessments


def summarize(assessments: list[RequirementAssessment]) -> SummaryCounts:
    counts = SummaryCounts(total_requirements=len(assessments))
    for a in assessments:
        in_scope = a.requirement_category == "software"
        if a.final_status == "YES":
            counts.yes += 1
            if in_scope:
                counts.software_scope_yes += 1
        elif a.final_status == "PARTIALLY":
            counts.partially += 1
            if in_scope:
                counts.software_scope_partially += 1
        else:
            counts.no += 1
            if in_scope:
                counts.software_scope_no += 1
        if not in_scope:
            counts.out_of_scope_count += 1
    return counts


def delete_job(conn: sqlite3.Connection, job_id: str) -> None:
    with conn:
        conn.execute("DELETE FROM requirement_assessments WHERE job_id = ?", (job_id,))
        conn.execute("DELETE FROM jobs WHERE job_id = ?", (job_id,))


def list_expired_jobs(conn: sqlite3.Connection, retention_days: int) -> list[str]:
    cutoff = datetime.now(UTC).timestamp() - retention_days * 86400
    rows = conn.execute("SELECT job_id, created_at FROM jobs").fetchall()
    expired = []
    for row in rows:
        try:
            created = datetime.fromisoformat(row["created_at"]).timestamp()
        except ValueError:
            continue
        if created < cutoff:
            expired.append(row["job_id"])
    return expired
