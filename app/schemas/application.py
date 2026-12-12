"""Request and response schemas for application management."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from app.schemas.interview import CandidateInterviewSummary


ApplicationStatus = Literal[
    "invited", "applied", "screening", "shortlisted",
    "interview_scheduled", "interview_completed", "selected", "rejected",
]


class ApplicationCreate(BaseModel):
    candidate_email: EmailStr
    resume_id: int | None = Field(default=None, ge=1)


class BulkApplicationCreate(BaseModel):
    applications: list[ApplicationCreate] = Field(min_length=1, max_length=500)


class InvitationAcceptance(BaseModel):
    token: str = Field(min_length=16, max_length=512)
    resume_id: int = Field(ge=1)


class ApplicationStatusUpdate(BaseModel):
    status: ApplicationStatus


class ApplicationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    application_id: int
    job_id: int
    candidate_id: int | None = None
    invited_email: EmailStr
    resume_id: int | None = None
    interview_id: int | None = None
    status: ApplicationStatus
    invitation_expiry: datetime | None = None
    invitation_accepted_at: datetime | None = None
    applied_at: datetime | None = None


class CandidateApplicationResponse(ApplicationResponse):
    """Candidate-owned application data with a safe interview summary."""

    interview: CandidateInterviewSummary | None = None


class RecruiterApplicationResponse(ApplicationResponse):
    """Organization-authorized application data with interview reference."""

    interview: CandidateInterviewSummary | None = None


class ApplicationCreateResponse(RecruiterApplicationResponse):
    """Create response that may include a one-time invitation token for invited candidates."""

    invitation_token: str | None = None


class BulkApplicationResult(BaseModel):
    application: ApplicationCreateResponse | None = None
    candidate_email: EmailStr
    error: str | None = None


class BulkApplicationResponse(BaseModel):
    results: list[BulkApplicationResult]
