"""Contract and authorization tests for the frontend-facing read APIs."""

import pytest
from fastapi import HTTPException

from app.main import app
from app.models.application import Application
from app.models.interview import Interview
from app.schemas.application import ApplicationResponse, CandidateApplicationResponse
from app.schemas.interview import CandidateInterviewResponse
from app.schemas.resume import ResumeResponse
from app.services import interview_service


class ScalarDB:
    def __init__(self, scalar_value=None, values=None):
        self.scalar_value = scalar_value
        self.values = list(values or [])

    def scalar(self, _statement):
        return self.scalar_value

    def scalars(self, _statement):
        return type("ScalarResult", (), {"all": lambda _self: self.values})()


def test_frontend_contract_routes_are_registered():
    paths = set(app.openapi()["paths"])
    assert "/candidate/applications" in paths
    assert "/interviews/{interview_id}/candidate" in paths
    assert "/interviews/{interview_id}" in paths
    assert "/organizations/{organization_id}/interviews" in paths
    assert "/organizations/{organization_id}/ai-interviewers" in paths


def test_application_responses_do_not_expose_invitation_tokens():
    application = Application(
        application_id=1,
        job_id=2,
        invited_email="candidate@example.com",
        status="invited",
    )
    application.invitation_token = "usable-secret-token"

    response = ApplicationResponse.model_validate(application)
    assert "invitation_token" not in response.model_dump()
    assert "invitation_token" not in ApplicationResponse.model_fields


def test_resume_responses_do_not_expose_storage_identifiers():
    assert "file_url" not in ResumeResponse.model_fields


def test_candidate_application_response_contains_only_safe_interview_summary():
    application = Application(
        application_id=1,
        job_id=2,
        candidate_id=3,
        invited_email="candidate@example.com",
        status="interview_scheduled",
    )
    application.interview = Interview(
        interview_id=4,
        application_id=1,
        ai_interviewer_id=5,
        scheduled_at=None,
        duration_minutes=30,
        status="scheduled",
        question_plan={"questions": [{"evaluation_criteria": ["internal"]}]},
    )

    response = CandidateApplicationResponse.model_validate(application)
    assert response.interview is not None
    assert response.interview.interview_id == 4
    assert response.interview_id == 4
    assert "question_plan" not in response.interview.model_dump()
    assert "invitation_token" not in response.model_dump()


def test_candidate_interview_response_cannot_contain_internal_plan():
    response = CandidateInterviewResponse(
        interview_id=4,
        application_id=1,
        scheduled_at=None,
        duration_minutes=30,
        status="scheduled",
        started_at=None,
        ended_at=None,
    )
    assert "question_plan" not in response.model_dump()
    assert "livekit_dispatch_id" not in response.model_dump()


def test_candidate_interview_lookup_rejects_non_owned_interview():
    with pytest.raises(HTTPException) as error:
        interview_service.candidate_interview(ScalarDB(), 4, 99)
    assert error.value.status_code == 404


def test_recruiter_interview_lookup_rejects_interview_outside_membership():
    with pytest.raises(HTTPException) as error:
        interview_service.recruiter_interview(ScalarDB(), 4, 99)
    assert error.value.status_code == 404
