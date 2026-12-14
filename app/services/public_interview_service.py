from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import logging
import secrets
from typing import Any
from uuid import uuid4

from fastapi import HTTPException, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.core.security import hash_password
from app.models.ai_interviewer import AIInterviewer
from app.models.application import Application
from app.models.candidate import Candidate
from app.models.interview import Interview
from app.models.job import Job
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.recruiter import Recruiter
from app.models.resume import Resume
from app.models.user import User
from app.schemas.interview import InterviewConfig, JobContext, PublicInterviewStartResponse
from app.schemas.resume import ParsedResume
from app.services.interview_service import (
    _candidate_context,
    _plan_interview,
    start_interview_for_candidate,
)
from app.services.resume_service import ResumeService

DEMO_ORGANIZATION_NAME = "SignalHire Practice Lab"
DEMO_RECRUITER_EMAIL = "practice-demo@signalhire.invalid"
DEMO_RECRUITER_NAME = "SignalHire Practice Team"
DEMO_JOB_TITLE = "Resume-Based Practice Interview"
DEMO_JOB_DESCRIPTION = (
    "A practice interview generated from the candidate resume. Ask simple definition "
    "and usage questions about technologies listed in the resume; do not ask about "
    "project workflows, architecture, or implementation."
)
DEMO_INTERVIEWER_NAME = "Practice Interviewer"
DEMO_INTERVIEWER_VOICE = "9626c31c-bec5-4cca-baa8-f8ba9e84c8bc"
DEMO_INTERVIEWER_PROMPT = (
    "You are a warm, professional interviewer conducting a resume-based practice interview. "
    "Ask only the planned questions. Keep questions simple: ask what a technology is or "
    "what it is used for. Do not ask about project workflows, architecture, implementation, "
    "or end-to-end designs. Keep any follow-up short and specific."
)
DEMO_INTERVIEWER_CONFIGURATION = {"max_follow_ups": 1, "temperature": 0.4}
DEFAULT_GROQ_MODEL = "openai/gpt-oss-120b"
PUBLIC_MIN_DURATION = 5
PUBLIC_MAX_DURATION = 60

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DemoContext:
    """Persistent demo organization data reused by every public interview."""

    organization_id: int
    job_id: int
    job_title: str
    job_description: str
    interviewer: AIInterviewer


def ensure_demo_context(db: Session) -> DemoContext:
    """Create or reuse the isolated organization that backs public practice interviews."""
    user = db.scalar(select(User).where(User.email == DEMO_RECRUITER_EMAIL))
    if user is None:
        user = User(
            name=DEMO_RECRUITER_NAME,
            email=DEMO_RECRUITER_EMAIL,
            password_hash=hash_password(secrets.token_urlsafe(32)),
            user_type="recruiter",
            is_active=True,
        )
        db.add(user)
        db.flush()

    recruiter = db.scalar(select(Recruiter).where(Recruiter.user_id == user.user_id))
    if recruiter is None:
        recruiter = Recruiter(user_id=user.user_id, designation="Practice Team")
        db.add(recruiter)
        db.flush()

    organization = db.scalar(
        select(Organization).where(func.lower(Organization.name) == DEMO_ORGANIZATION_NAME.casefold())
    )
    if organization is None:
        organization = Organization(
            name=DEMO_ORGANIZATION_NAME,
            website=None,
            industry="Practice interviews",
            created_by=recruiter.recruiter_id,
        )
        db.add(organization)
        db.flush()

    membership = db.scalar(
        select(OrganizationMember).where(
            OrganizationMember.organization_id == organization.organization_id,
            OrganizationMember.recruiter_id == recruiter.recruiter_id,
        )
    )
    if membership is None:
        membership = OrganizationMember(
            organization_id=organization.organization_id,
            recruiter_id=recruiter.recruiter_id,
            role="admin",
        )
        db.add(membership)
        db.flush()

    job = db.scalar(
        select(Job)
        .where(
            Job.organization_id == organization.organization_id,
            Job.title == DEMO_JOB_TITLE,
            Job.created_by == recruiter.recruiter_id,
        )
        .order_by(Job.job_id)
    )
    if job is None:
        job = Job(
            organization_id=organization.organization_id,
            created_by=recruiter.recruiter_id,
            title=DEMO_JOB_TITLE,
            description=DEMO_JOB_DESCRIPTION,
            requirements={},
            employment_type="practice",
            experience_required="any",
            status="active",
        )
        db.add(job)
        db.flush()

    interviewer = db.scalar(
        select(AIInterviewer).where(
            AIInterviewer.organization_id == organization.organization_id,
            AIInterviewer.name == DEMO_INTERVIEWER_NAME,
        )
    )
    if interviewer is None:
        interviewer = AIInterviewer(
            organization_id=organization.organization_id,
            name=DEMO_INTERVIEWER_NAME,
        )
        db.add(interviewer)
        db.flush()

    interviewer.model_provider = "groq"
    interviewer.model_name = get_settings().groq_model or DEFAULT_GROQ_MODEL
    interviewer.system_prompt = DEMO_INTERVIEWER_PROMPT
    interviewer.voice = DEMO_INTERVIEWER_VOICE
    interviewer.configuration = dict(DEMO_INTERVIEWER_CONFIGURATION)
    interviewer.is_active = True
    db.commit()
    db.refresh(interviewer)

    return DemoContext(
        organization_id=organization.organization_id,
        job_id=job.job_id,
        job_title=job.title,
        job_description=job.description or DEMO_JOB_DESCRIPTION,
        interviewer=interviewer,
    )


def _guest_name(name: str | None, parsed: ParsedResume | None) -> str:
    explicit = (name or "").strip()
    if explicit:
        return explicit[:150]
    parsed_name = (parsed.personal_information.name if parsed is not None else None) or ""
    return parsed_name.strip()[:150] or "Guest Candidate"


async def start_public_interview(
    db: Session,
    upload: UploadFile,
    dispatch_client: Any,
    *,
    candidate_name: str | None = None,
    duration_minutes: int = 20,
    settings: Settings | None = None,
    now: datetime | None = None,
) -> PublicInterviewStartResponse:
    """Create a guest candidate, resume plan, interview, dispatch, and room token."""
    if not (PUBLIC_MIN_DURATION <= duration_minutes <= PUBLIC_MAX_DURATION):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"duration_minutes must be between {PUBLIC_MIN_DURATION} and {PUBLIC_MAX_DURATION}",
        )

    settings = settings or get_settings()
    current_time = now or datetime.now(timezone.utc)
    demo = ensure_demo_context(db)

    guest_email = f"guest-{uuid4().hex}@demo.invalid"
    user = User(
        name="Guest Candidate",
        email=guest_email,
        password_hash=hash_password(secrets.token_urlsafe(32)),
        user_type="candidate",
        is_active=True,
    )
    candidate = Candidate(user=user)
    db.add(user)
    db.flush()
    db.add(candidate)
    db.flush()

    resume_service = ResumeService()
    resume: Resume = await resume_service.upload(db, user, upload)
    parse_run = await resume_service.parse_existing_resume_async(db, resume, suppress_errors=False)
    if parse_run is None or parse_run.status != "completed":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Resume could not be parsed into interview context",
        )
    extracted = parse_run.extracted_data if isinstance(parse_run.extracted_data, dict) else {}
    logger.info(
        "Practice resume parse completed: resume_id=%s parse_id=%s status=%s has_data=%s fields=%s",
        resume.resume_id,
        parse_run.parse_id,
        parse_run.status,
        bool(extracted),
        sorted(extracted.keys()),
    )
    parsed: ParsedResume | None = None
    if parse_run.extracted_data:
        try:
            parsed = ParsedResume.model_validate(parse_run.extracted_data)
        except Exception:
            parsed = None

    user.name = _guest_name(candidate_name, parsed)
    if parsed is not None:
        candidate.phone = parsed.personal_information.phone
    if parsed is not None and parsed.education:
        candidate.degree = parsed.education[0].degree
        candidate.university = parsed.education[0].institution

    logger.info(
        "Practice resume structure: resume_id=%s valid=%s skills=%s work_experience=%s projects=%s education=%s",
        resume.resume_id,
        parsed is not None,
        len(parsed.skills) if parsed is not None else 0,
        len(parsed.work_experience) if parsed is not None else 0,
        len(parsed.projects) if parsed is not None else 0,
        len(parsed.education) if parsed is not None else 0,
    )

    application = Application(
        job_id=demo.job_id,
        candidate_id=candidate.candidate_id,
        invited_email=guest_email,
        resume_id=resume.resume_id,
        status="interview_scheduled",
    )
    db.add(application)
    db.flush()

    config = InterviewConfig(
        job_context=JobContext(
            job_id=demo.job_id,
            title=demo.job_title,
            description=demo.job_description,
            requirements={},
        ),
        duration_minutes=duration_minutes,
        interview_type="mixed",
        recruiter_questions=[],
        topics=[],
        candidate_context=_candidate_context(db, application),
        question_style="simple",
    )
    context = config.candidate_context
    logger.info(
        "Practice planner input: resume_id=%s context_present=%s skills=%s projects=%s project_details=%s roles=%s highlights=%s",
        resume.resume_id,
        context is not None,
        len(context.skills) if context is not None else 0,
        len(context.projects) if context is not None else 0,
        len(context.project_details) if context is not None else 0,
        len(context.recent_roles) if context is not None else 0,
        len(context.experience_highlights) if context is not None else 0,
    )
    plan = _plan_interview(config, demo.interviewer)
    logger.info(
        "Practice question plan created: resume_id=%s question_count=%s sources=%s",
        resume.resume_id,
        len(plan.questions),
        [question.source for question in plan.questions],
    )

    interview = Interview(
        application_id=application.application_id,
        ai_interviewer_id=demo.interviewer.ai_interviewer_id,
        scheduled_at=current_time,
        duration_minutes=duration_minutes,
        question_plan=plan.model_dump(mode="json"),
        status="scheduled",
        livekit_dispatch_state="none",
    )
    db.add(interview)
    db.commit()
    db.refresh(interview)

    started = await start_interview_for_candidate(
        db,
        interview.interview_id,
        candidate.candidate_id,
        dispatch_client,
        settings,
        current_time,
    )
    return PublicInterviewStartResponse(
        interview_id=interview.interview_id,
        question_count=len(plan.questions),
        **started.model_dump(),
    )
