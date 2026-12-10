"""Application management business logic."""

from datetime import datetime, timedelta, timezone
import hashlib
import secrets

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.application import Application
from app.models.candidate import Candidate
from app.models.job import Job
from app.models.organization_member import OrganizationMember
from app.models.resume import Resume
from app.models.user import User
from app.schemas.application import ApplicationCreate, ApplicationStatusUpdate
from app.services.resume_service import ResumeService


STATUS_TRANSITIONS: dict[str, set[str]] = {
    "invited": {"applied", "rejected"},
    "applied": {"screening", "rejected"},
    "screening": {"shortlisted", "rejected"},
    "shortlisted": {"interview_scheduled", "rejected"},
    "interview_scheduled": {"interview_completed", "rejected"},
    "interview_completed": {"selected", "rejected"},
    "selected": set(),
    "rejected": set(),
}


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _job_or_404(db: Session, organization_id: int, job_id: int) -> Job:
    job = db.scalar(select(Job).where(Job.job_id == job_id, Job.organization_id == organization_id))
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


def _candidate_by_email(db: Session, email: str) -> Candidate | None:
    return db.scalar(
        select(Candidate).join(User, User.user_id == Candidate.user_id).where(
            func.lower(User.email) == email.strip().lower()
        )
    )


def _duplicate(db: Session, job_id: int, email: str, candidate_id: int | None) -> bool:
    conditions = [Application.job_id == job_id]
    if candidate_id is None:
        conditions.append(func.lower(Application.invited_email) == email.lower())
    else:
        conditions.append(Application.candidate_id == candidate_id)
    return db.scalar(select(Application.application_id).where(*conditions).limit(1)) is not None


def create_application(db: Session, organization_id: int, job_id: int, data: ApplicationCreate) -> tuple[Application, str | None]:
    _job_or_404(db, organization_id, job_id)
    email = str(data.candidate_email).lower()
    candidate = _candidate_by_email(db, email)
    if _duplicate(db, job_id, email, candidate.candidate_id if candidate else None):
        raise HTTPException(status_code=409, detail="Candidate already has an application for this job")
    if candidate and data.resume_id is not None:
        resume = db.scalar(select(Resume).where(Resume.resume_id == data.resume_id, Resume.candidate_id == candidate.candidate_id))
        if resume is None:
            raise HTTPException(status_code=400, detail="Resume does not belong to the registered candidate")
    if not candidate and data.resume_id is not None:
        raise HTTPException(status_code=400, detail="Unregistered candidates cannot have a resume attached")

    token = secrets.token_urlsafe(32) if candidate is None else None
    application = Application(
        job_id=job_id,
        candidate_id=candidate.candidate_id if candidate else None,
        invited_email=email,
        resume_id=data.resume_id if candidate else None,
        status="applied" if candidate else "invited",
        invitation_token_hash=_token_hash(token) if token else None,
        invitation_expiry=datetime.now(timezone.utc) + timedelta(hours=72) if token else None,
    )
    try:
        db.add(application)
        db.flush()
        db.commit()
        db.refresh(application)
        if candidate and data.resume_id is not None:
            ResumeService().parse_existing_resume(db, resume, suppress_errors=True)
        return application, token
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Candidate already has an application for this job") from exc
    except Exception:
        db.rollback()
        raise


def create_bulk_applications(db: Session, organization_id: int, job_id: int, items: list[ApplicationCreate]) -> list[dict]:
    _job_or_404(db, organization_id, job_id)
    results: list[dict] = []
    for item in items:
        try:
            application, token = create_application(db, organization_id, job_id, item)
            results.append({"candidate_email": item.candidate_email, "application": application, "invitation_token": token})
        except HTTPException as exc:
            results.append({"candidate_email": item.candidate_email, "error": exc.detail})
    return results


def list_applications(db: Session, organization_id: int, job_id: int) -> list[Application]:
    _job_or_404(db, organization_id, job_id)
    return list(db.scalars(select(Application).where(Application.job_id == job_id).order_by(Application.application_id)).all())


def list_candidate_applications(db: Session, candidate_id: int) -> list[Application]:
    """Return only applications owned by the authenticated candidate."""
    return list(
        db.scalars(
            select(Application)
            .where(Application.candidate_id == candidate_id)
            .order_by(Application.application_id)
        ).all()
    )


def get_application(db: Session, application_id: int) -> Application:
    application = db.get(Application, application_id)
    if application is None:
        raise HTTPException(status_code=404, detail="Application not found")
    return application


def recruiter_application(db: Session, application_id: int, recruiter_id: int) -> Application:
    application = db.scalar(
        select(Application).join(Job, Job.job_id == Application.job_id).join(
            OrganizationMember,
            (OrganizationMember.organization_id == Job.organization_id)
            & (OrganizationMember.recruiter_id == recruiter_id),
        ).where(Application.application_id == application_id)
    )
    if application is None:
        raise HTTPException(status_code=404, detail="Application not found")
    return application


def recruiter_application_resume(db: Session, application_id: int, recruiter_id: int) -> Resume:
    """Return an application's resume only after organization membership is verified."""
    application = recruiter_application(db, application_id, recruiter_id)
    if application.resume_id is None or application.candidate_id is None:
        raise HTTPException(status_code=404, detail="Application has no attached resume")
    resume = db.scalar(
        select(Resume).where(
            Resume.resume_id == application.resume_id,
            Resume.candidate_id == application.candidate_id,
        )
    )
    if resume is None:
        raise HTTPException(status_code=404, detail="Resume not found")
    return resume


def get_candidate_application(db: Session, application_id: int, candidate_id: int) -> Application:
    application = db.scalar(select(Application).where(Application.application_id == application_id, Application.candidate_id == candidate_id))
    if application is None:
        raise HTTPException(status_code=404, detail="Application not found")
    return application


def accept_invitation(db: Session, current_user: User, token: str) -> Application:
    if current_user.candidate is None:
        raise HTTPException(status_code=403, detail="Candidate access is required")
    application = db.scalar(select(Application).where(Application.invitation_token_hash == _token_hash(token)))
    if application is None or application.candidate_id is not None:
        raise HTTPException(status_code=400, detail="Invalid or already-used invitation token")
    now = datetime.now(timezone.utc)
    if application.invitation_expiry is None or application.invitation_expiry <= now:
        raise HTTPException(status_code=400, detail="Invitation token has expired")
    if current_user.email.lower() != application.invited_email.lower():
        raise HTTPException(status_code=403, detail="Invitation email does not match the authenticated candidate")
    application.candidate_id = current_user.candidate.candidate_id
    application.invitation_accepted_at = now
    application.status = "applied"
    application.invitation_token_hash = None
    application.invitation_expiry = None
    try:
        db.commit()
        db.refresh(application)
        return application
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Candidate already has an application for this job") from exc


def update_application_status(db: Session, application_id: int, data: ApplicationStatusUpdate) -> Application:
    application = get_application(db, application_id)
    allowed = STATUS_TRANSITIONS.get(application.status, set())
    if data.status not in allowed:
        raise HTTPException(status_code=409, detail=f"Invalid application status transition: {application.status} -> {data.status}")
    application.status = data.status
    db.commit()
    db.refresh(application)
    return application


def delete_application(db: Session, application_id: int) -> None:
    application = get_application(db, application_id)
    db.delete(application)
    db.commit()
