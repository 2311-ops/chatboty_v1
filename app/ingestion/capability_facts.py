"""Capability-fact registry: one machine-extracted fact per (source file,
section heading) group, always pointing at the real chunk(s) it came from.

This is deliberately a lightweight heuristic layer on top of retrieval, not a
replacement for it - `verification_status` starts at `machine_extracted` and
an administrator can flip it to `approved` later via a plain SQL UPDATE,
without any code change, exactly as required.
"""

import hashlib
import sqlite3
from datetime import UTC, datetime

_MODULE_NAME_MAP = {
    "Symbiot_Configurator.pdf": "Configurator",
    "Symbiot_Dashboards.pdf": "Dashboards",
    "Symbiot_DataMaster.pdf": "DataMaster",
    "Symbiot_DeviceState_Management.pdf": "Device State Management",
    "Symbiot_HES Operator_features.pdf": "HES Operator",
    "Symbiot_Management_Plugin.pdf": "Management",
    "Symbiot_MeterConfigurator_Plugin.pdf": "MeterConfigurator",
    "Symbiot_Reader.pdf": "Reader",
    "Symbiot_Reporter.pdf": "Reporter",
    "Symbiot_Scheduler.pdf": "Scheduler",
}

_MAX_FACTS_PER_SOURCE = 400
_DESCRIPTION_MAX_CHARS = 400


def module_name_for_source(source_file: str) -> str:
    return _MODULE_NAME_MAP.get(source_file, source_file.rsplit(".", 1)[0])


def extract_facts_from_chunks(source_file: str, chunk_records: list[dict]) -> list[dict]:
    """Group chunks by section heading and emit one capability fact per group,
    each carrying the evidence references it was derived from."""
    module_name = module_name_for_source(source_file)
    groups: dict[str, list[dict]] = {}
    for record in chunk_records:
        heading = record["section_heading"] or record["subsection_heading"] or "General"
        groups.setdefault(heading, []).append(record)

    now = datetime.now(UTC).isoformat()
    facts = []
    for heading, records in list(groups.items())[:_MAX_FACTS_PER_SOURCE]:
        description = " ".join(r["chunk_text"] for r in records[:2])[:_DESCRIPTION_MAX_CHARS]
        evidence = [
            {
                "source_file": r["source_file"],
                "page_number": r["page_number"],
                "section": heading,
                "excerpt": r["chunk_text"][:200],
                "relevance_score": 1.0,
                "trust_namespace": r["trust_namespace"],
                "document_version": r["source_version"],
            }
            for r in records[:3]
        ]
        fact_id = hashlib.sha256(f"{source_file}:{heading}".encode()).hexdigest()[:16]
        facts.append(
            {
                "fact_id": fact_id,
                "product_family": "Symbiot",
                "module_name": module_name,
                "capability_name": heading,
                "capability_description": description,
                "supported_conditions": [],
                "limitations": [],
                "configuration_dependencies": [],
                "integration_dependencies": [],
                "deployment_dependencies": [],
                "evidence_references": evidence,
                "source_version": records[0]["source_version"],
                "verification_status": "machine_extracted",
                "approved_by": None,
                "created_at": now,
                "updated_at": now,
            }
        )
    return facts


def upsert_facts(conn: sqlite3.Connection, facts: list[dict]) -> None:
    from app.persistence.database import dumps

    with conn:
        for f in facts:
            conn.execute(
                """
                INSERT INTO capability_facts (
                    fact_id, product_family, module_name, capability_name, capability_description,
                    supported_conditions, limitations, configuration_dependencies,
                    integration_dependencies, deployment_dependencies, evidence_references,
                    source_version, verification_status, approved_by, created_at, updated_at
                ) VALUES (:fact_id, :product_family, :module_name, :capability_name, :capability_description,
                    :supported_conditions, :limitations, :configuration_dependencies,
                    :integration_dependencies, :deployment_dependencies, :evidence_references,
                    :source_version, :verification_status, :approved_by, :created_at, :updated_at)
                ON CONFLICT(fact_id) DO UPDATE SET
                    capability_description=excluded.capability_description,
                    evidence_references=excluded.evidence_references,
                    updated_at=excluded.updated_at
                WHERE capability_facts.verification_status = 'machine_extracted'
                """,
                {
                    **f,
                    "supported_conditions": dumps(f["supported_conditions"]),
                    "limitations": dumps(f["limitations"]),
                    "configuration_dependencies": dumps(f["configuration_dependencies"]),
                    "integration_dependencies": dumps(f["integration_dependencies"]),
                    "deployment_dependencies": dumps(f["deployment_dependencies"]),
                    "evidence_references": dumps(f["evidence_references"]),
                },
            )


def delete_facts_for_source(conn: sqlite3.Connection, source_file: str) -> None:
    with conn:
        conn.execute(
            "DELETE FROM capability_facts WHERE fact_id IN "
            "(SELECT fact_id FROM capability_facts WHERE evidence_references LIKE ?) "
            "AND verification_status = 'machine_extracted'",
            (f'%"source_file": "{source_file}"%',),
        )
