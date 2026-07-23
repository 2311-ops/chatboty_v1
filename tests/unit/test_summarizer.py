from datetime import UTC, datetime
from unittest.mock import MagicMock

from app.agent.schemas import (
    AtomicAssessment,
    ComplianceJob,
    JobStatus,
    RequirementAssessment,
)
from app.compliance.summarizer import ComplianceReportSummary, summarize_compliance_report
from app.persistence import jobs as jobs_repo


def _summary() -> ComplianceReportSummary:
    return ComplianceReportSummary(
        overall_summary="Most requirements are not documented in the approved evidence.",
        status_explanation="The sheet is mostly NO because approved evidence was not found.",
        pros=["Clear evidence boundary."],
        cons=["Many requirements remain unsupported."],
        obstacles=["Missing approved documentation."],
        applicable_reasons=["Supported items cite approved evidence."],
        non_applicable_reasons=["Unsupported items lack approved evidence."],
        sales_next_steps=["Ask product owners for approved proof."],
        requirement_highlights=["Outage notification is partially supported."],
        caveats=["This summary is limited to saved assessments."],
    )


def _assessment() -> RequirementAssessment:
    return RequirementAssessment(
        requirement_id="r1",
        original_text="Provide outage notification.",
        final_status="PARTIALLY",
        customer_comment="Partially supported based on reviewed evidence.",
        atomic_assessments=[
            AtomicAssessment(
                claim_id="c1",
                status="PARTIALLY",
                rationale="Some evidence exists.",
                supported_capability="Outage notification",
                missing_elements=["Customer-specific SLA proof"],
                implementation_conditions=["Configure notifications"],
                evidence=[],
                confidence=0.7,
            )
        ],
        confidence=0.7,
    )


def test_saved_requirement_assessments_round_trip(tmp_db):
    job = ComplianceJob(
        job_id="00000000-0000-0000-0000-000000000001",
        customer_name="Acme",
        project_name="Metering",
        source_filename="rfp.pdf",
        status=JobStatus.COMPLETED,
        created_at=datetime.now(UTC),
    )
    jobs_repo.create_job(tmp_db, job)
    jobs_repo.save_requirement_assessments(tmp_db, job.job_id, [_assessment()])

    loaded = jobs_repo.get_requirement_assessment_models(tmp_db, job.job_id)

    assert len(loaded) == 1
    assert loaded[0].final_status == "PARTIALLY"
    assert loaded[0].atomic_assessments[0].supported_capability == "Outage notification"


def test_summarizer_uses_structured_llm_output():
    llm = MagicMock()
    structured = MagicMock()
    structured.invoke.return_value = _summary()
    llm.with_structured_output.return_value = structured

    result = summarize_compliance_report(
        llm,
        customer_name="Acme",
        project_name="Metering",
        assessments=[_assessment()],
    )

    assert result.pros == ["Clear evidence boundary."]
    prompt = structured.invoke.call_args.args[0]
    assert "Customer: Acme" in prompt
    assert "Outage notification" in prompt
    assert "Output language: English" in prompt


def test_summarizer_can_request_arabic_structured_output():
    llm = MagicMock()
    structured = MagicMock()
    structured.invoke.return_value = _summary()
    llm.with_structured_output.return_value = structured

    summarize_compliance_report(
        llm,
        customer_name="Acme",
        project_name="Metering",
        assessments=[_assessment()],
        language="ar",
    )

    prompt = structured.invoke.call_args.args[0]
    assert "Output language: Arabic" in prompt
    assert "Keep the compliance status labels YES, PARTIALLY, and NO exactly in English" in prompt


def test_summarizer_can_skip_llm_for_stable_local_summary():
    llm = MagicMock()

    result = summarize_compliance_report(
        llm,
        customer_name="Acme",
        project_name="Metering",
        assessments=[_assessment()],
        use_llm=False,
    )

    assert "Acme / Metering" in result.overall_summary
    assert result.sales_next_steps
    llm.with_structured_output.assert_not_called()


def test_summarizer_can_skip_llm_for_arabic_summary():
    llm = MagicMock()

    result = summarize_compliance_report(
        llm,
        customer_name="Acme",
        project_name="Metering",
        assessments=[_assessment()],
        use_llm=False,
        language="ar",
    )

    assert "بالنسبة" in result.overall_summary
    assert "YES" in result.status_explanation
    assert result.sales_next_steps
    llm.with_structured_output.assert_not_called()
