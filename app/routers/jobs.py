"""Job management routes."""

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.orm import Session

from app.core.dependencies import get_organization_member, require_roles
from app.database import get_db
from app.models.job import Job
from app.models.organization_member import OrganizationMember
from app.models.user import User
from app.schemas.job import JobCreate, JobResponse, JobStatusUpdate, JobUpdate
from app.services.job_service import (
    change_job_status,
    create_job,
    delete_job,
    get_job,
    list_jobs,
    update_job,
)


router = APIRouter(prefix="/organizations/{organization_id}/jobs", tags=["jobs"])


@router.post("", response_model=JobResponse, status_code=status.HTTP_201_CREATED)
def create(
    organization_id: int,
    data: JobCreate,
    current_user: User = Depends(require_roles("recruiter")),
    membership: OrganizationMember = Depends(get_organization_member),
    db: Session = Depends(get_db),
) -> Job:
    return create_job(db, organization_id, current_user, membership, data)


@router.get("", response_model=list[JobResponse])
def list_for_organization(
    organization_id: int,
    _membership: OrganizationMember = Depends(get_organization_member),
    db: Session = Depends(get_db),
) -> list[Job]:
    return list_jobs(db, organization_id)


@router.get("/{job_id}", response_model=JobResponse)
def retrieve(
    organization_id: int,
    job_id: int,
    _membership: OrganizationMember = Depends(get_organization_member),
    db: Session = Depends(get_db),
) -> Job:
    return get_job(db, organization_id, job_id)


@router.patch("/{job_id}", response_model=JobResponse)
def update(
    organization_id: int,
    job_id: int,
    data: JobUpdate,
    _membership: OrganizationMember = Depends(get_organization_member),
    db: Session = Depends(get_db),
) -> Job:
    return update_job(db, organization_id, job_id, data)


@router.delete("/{job_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove(
    organization_id: int,
    job_id: int,
    current_user: User = Depends(require_roles("recruiter")),
    membership: OrganizationMember = Depends(get_organization_member),
    db: Session = Depends(get_db),
) -> Response:
    delete_job(db, organization_id, job_id, current_user, membership)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.patch("/{job_id}/status", response_model=JobResponse)
def change_status(
    organization_id: int,
    job_id: int,
    data: JobStatusUpdate,
    _membership: OrganizationMember = Depends(get_organization_member),
    db: Session = Depends(get_db),
) -> Job:
    return change_job_status(db, organization_id, job_id, data)
