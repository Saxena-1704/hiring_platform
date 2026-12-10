"""Job management business logic."""

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.job import Job
from app.models.organization_member import OrganizationMember
from app.models.user import User
from app.schemas.job import JobCreate, JobStatus, JobStatusUpdate, JobUpdate


STATUS_TRANSITIONS: dict[str, set[str]] = {
    "draft": {"active"},
    "active": {"paused", "closed"},
    "paused": {"active", "closed"},
    "closed": set(),
}


def _recruiter_id(current_user: User) -> int:
    if current_user.user_type != "recruiter" or current_user.recruiter is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Recruiter access is required")
    return current_user.recruiter.recruiter_id


def _job_or_404(db: Session, organization_id: int, job_id: int) -> Job:
    job = db.scalar(
        select(Job).where(Job.organization_id == organization_id, Job.job_id == job_id)
    )
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    return job


def create_job(
    db: Session,
    organization_id: int,
    current_user: User,
    membership: OrganizationMember,
    data: JobCreate,
) -> Job:
    recruiter_id = _recruiter_id(current_user)
    if membership.organization_id != organization_id or membership.recruiter_id != recruiter_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not a member of this organization")
    try:
        job = Job(
            organization_id=organization_id,
            created_by=recruiter_id,
            title=data.title.strip(),
            description=data.description,
            requirements=data.requirements if data.requirements is not None else {},
            employment_type=data.employment_type,
            experience_required=data.experience_required,
            status="draft",
        )
        db.add(job)
        db.flush()
        db.commit()
        db.refresh(job)
        return job
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Could not create job") from exc
    except Exception:
        db.rollback()
        raise


def list_jobs(db: Session, organization_id: int) -> list[Job]:
    return list(
        db.scalars(
            select(Job)
            .where(Job.organization_id == organization_id)
            .order_by(Job.job_id)
        ).all()
    )


def get_job(db: Session, organization_id: int, job_id: int) -> Job:
    return _job_or_404(db, organization_id, job_id)


def update_job(db: Session, organization_id: int, job_id: int, data: JobUpdate) -> Job:
    job = _job_or_404(db, organization_id, job_id)
    if job.status == "closed":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Closed jobs cannot be edited")
    for field, value in data.model_dump(exclude_unset=True).items():
        if field == "title" and value is not None:
            value = value.strip()
        setattr(job, field, value)
    try:
        db.commit()
        db.refresh(job)
        return job
    except Exception:
        db.rollback()
        raise


def delete_job(
    db: Session,
    organization_id: int,
    job_id: int,
    current_user: User,
    membership: OrganizationMember,
) -> None:
    recruiter_id = _recruiter_id(current_user)
    job = _job_or_404(db, organization_id, job_id)
    if job.status != "draft":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Only draft jobs can be deleted")
    if membership.role != "admin" and job.created_by != recruiter_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only the job creator or an organization admin can delete this job")
    try:
        db.delete(job)
        db.commit()
    except Exception:
        db.rollback()
        raise


def change_job_status(
    db: Session,
    organization_id: int,
    job_id: int,
    data: JobStatusUpdate,
) -> Job:
    job = _job_or_404(db, organization_id, job_id)
    new_status: JobStatus = data.status
    allowed = STATUS_TRANSITIONS.get(job.status or "draft", set())
    if new_status not in allowed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Invalid job status transition: {job.status} -> {new_status}",
        )
    job.status = new_status
    try:
        db.commit()
        db.refresh(job)
        return job
    except Exception:
        db.rollback()
        raise
