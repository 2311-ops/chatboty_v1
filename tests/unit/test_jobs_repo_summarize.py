"""Unit tests for jobs.summarize()'s software-scope adjusted counts and the
requirement_category round-trip through save/load."""

from datetime import UTC, datetime

from app.agent.schemas import ComplianceJob, JobStatus, RequirementAssessment
from app.persistence import jobs as jobs_repo


def _assessment(
    requirement_id: str, final_status: str, requirement_category: str = "software"
) -> RequirementAssessment:
    return RequirementAssessment(
        requirement_id=requirement_id,
        original_text="text",
        final_status=final_status,
        customer_comment="comment",
        requirement_category=requirement_category,
        confidence=0.8,
    )


class TestSummarize:
    def test_raw_counts_include_all_rows_regardless_of_category(self):
        assessments = [
            _assessment("r1", "YES", "software"),
            _assessment("r2", "NO", "hardware"),
            _assessment("r3", "PARTIALLY", "certification"),
        ]
        counts = jobs_repo.summarize(assessments)
        assert counts.total_requirements == 3
        assert counts.yes == 1
        assert counts.no == 1
        assert counts.partially == 1

    def test_out_of_scope_rows_excluded_from_software_scope_counts(self):
        assessments = [
            _assessment("r1", "YES", "software"),
            _assessment("r2", "NO", "hardware"),
            _assessment("r3", "NO", "certification"),
            _assessment("r4", "PARTIALLY", "software"),
        ]
        counts = jobs_repo.summarize(assessments)
        assert counts.out_of_scope_count == 2
        assert counts.software_scope_yes == 1
        assert counts.software_scope_partially == 1
        assert counts.software_scope_no == 0

    def test_all_software_scope_matches_raw_counts(self):
        assessments = [
            _assessment("r1", "YES", "software"),
            _assessment("r2", "NO", "software"),
        ]
        counts = jobs_repo.summarize(assessments)
        assert counts.out_of_scope_count == 0
        assert counts.software_scope_yes == counts.yes
        assert counts.software_scope_no == counts.no


def test_requirement_category_round_trips_through_save_and_load(tmp_db):
    job = ComplianceJob(
        job_id="00000000-0000-0000-0000-000000000002",
        customer_name="Acme",
        project_name="Metering",
        source_filename="rfp.pdf",
        status=JobStatus.COMPLETED,
        created_at=datetime.now(UTC),
    )
    jobs_repo.create_job(tmp_db, job)
    jobs_repo.save_requirement_assessments(
        tmp_db, job.job_id, [_assessment("r1", "NO", "hardware")]
    )

    loaded = jobs_repo.get_requirement_assessment_models(tmp_db, job.job_id)

    assert len(loaded) == 1
    assert loaded[0].requirement_category == "hardware"
