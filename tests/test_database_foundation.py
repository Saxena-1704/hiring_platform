"""Non-destructive tests for the SQLAlchemy database foundation."""

from sqlalchemy import ForeignKeyConstraint
from sqlalchemy.orm import configure_mappers

from app.database import Base
from app.models import (
    AIInterviewer,
    Application,
    Candidate,
    Evaluation,
    Interview,
    InterviewTranscript,
    Job,
    Organization,
    OrganizationMember,
    Recruiter,
    Resume,
    ResumeParseRun,
    User,
)


EXPECTED_TABLES = {
    "users",
    "recruiters",
    "candidates",
    "organizations",
    "organization_members",
    "jobs",
    "resumes",
    "resume_parse_runs",
    "applications",
    "ai_interviewers",
    "interviews",
    "interview_transcripts",
    "evaluations",
    "revoked_tokens",
    "rate_limit_buckets",
}


def test_all_models_register_expected_tables() -> None:
    assert set(Base.metadata.tables) == EXPECTED_TABLES
    assert len(Base.metadata.tables) == 15


def test_all_models_and_relationships_configure() -> None:
    configure_mappers()
    models = [
        User,
        Recruiter,
        Candidate,
        Organization,
        OrganizationMember,
        Job,
        Resume,
        ResumeParseRun,
        Application,
        AIInterviewer,
        Interview,
        InterviewTranscript,
        Evaluation,
    ]
    for model in models:
        assert model.__mapper__.relationships


def test_composite_foreign_keys_are_preserved() -> None:
    jobs = Base.metadata.tables["jobs"]
    applications = Base.metadata.tables["applications"]

    assert any(
        isinstance(constraint, ForeignKeyConstraint)
        and [element.target_fullname for element in constraint.elements]
        == [
            "organization_members.organization_id",
            "organization_members.recruiter_id",
        ]
        for constraint in jobs.constraints
    )
    assert any(
        isinstance(constraint, ForeignKeyConstraint)
        and [element.target_fullname for element in constraint.elements]
        == ["resumes.resume_id", "resumes.candidate_id"]
        for constraint in applications.constraints
    )


def test_postgresql_defaults_and_timezone_columns_are_declared() -> None:
    for table in Base.metadata.tables.values():
        for column in table.columns:
            if (
                column.name.endswith("_at")
                or column.name in {"invitation_expiry", "scheduled_at", "started_at", "ended_at"}
            ):
                assert getattr(column.type, "timezone", False)

    assert str(Base.metadata.tables["jobs"].c.requirements.server_default.arg) == "'{}'::jsonb"
    assert str(Base.metadata.tables["applications"].c.status.server_default.arg) == "'invited'"
