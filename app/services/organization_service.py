"""Organization and membership business logic."""

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.recruiter import Recruiter
from app.models.user import User
from app.schemas.organization import OrganizationCreate, OrganizationUpdate


def _recruiter_or_forbidden(current_user: User) -> Recruiter:
    recruiter = current_user.recruiter
    if current_user.user_type != "recruiter" or recruiter is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Recruiter access is required")
    return recruiter


def _organization_or_404(db: Session, organization_id: int) -> Organization:
    organization = db.get(Organization, organization_id)
    if organization is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Organization not found")
    return organization


def _duplicate_organization_name() -> HTTPException:
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Organization name is already registered")


def create_organization(db: Session, current_user: User, data: OrganizationCreate) -> Organization:
    recruiter = _recruiter_or_forbidden(current_user)
    organization_name = data.name.strip()
    if db.scalar(select(Organization).where(func.lower(Organization.name) == organization_name.lower())):
        raise _duplicate_organization_name()
    try:
        organization = Organization(
            name=organization_name,
            website=data.website,
            industry=data.industry,
            created_by=recruiter.recruiter_id,
        )
        db.add(organization)
        db.flush()
        db.add(
            OrganizationMember(
                organization_id=organization.organization_id,
                recruiter_id=recruiter.recruiter_id,
                role="admin",
            )
        )
        db.commit()
        db.refresh(organization)
        return organization
    except IntegrityError as exc:
        db.rollback()
        raise _duplicate_organization_name() from exc
    except Exception:
        db.rollback()
        raise


def list_organizations(db: Session, current_user: User) -> list[Organization]:
    recruiter = _recruiter_or_forbidden(current_user)
    return list(
        db.scalars(
            select(Organization)
            .join(OrganizationMember, OrganizationMember.organization_id == Organization.organization_id)
            .where(OrganizationMember.recruiter_id == recruiter.recruiter_id)
            .order_by(Organization.organization_id)
        ).all()
    )


def get_organization(db: Session, organization_id: int) -> Organization:
    return _organization_or_404(db, organization_id)


def update_organization(db: Session, organization_id: int, data: OrganizationUpdate) -> Organization:
    organization = _organization_or_404(db, organization_id)
    for field, value in data.model_dump(exclude_unset=True).items():
        if field == "name" and value is None:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Organization name cannot be null")
        if field == "name":
            normalized_name = value.strip()
            duplicate = db.scalar(
                select(Organization).where(
                    func.lower(Organization.name) == normalized_name.lower(),
                    Organization.organization_id != organization_id,
                )
            )
            if duplicate is not None:
                raise _duplicate_organization_name()
            value = normalized_name
        setattr(organization, field, value.strip() if field == "name" and value is not None else value)
    try:
        db.commit()
        db.refresh(organization)
        return organization
    except Exception:
        db.rollback()
        raise


def list_members(db: Session, organization_id: int) -> list[OrganizationMember]:
    _organization_or_404(db, organization_id)
    return list(
        db.scalars(
            select(OrganizationMember)
            .options(selectinload(OrganizationMember.recruiter).selectinload(Recruiter.user))
            .where(OrganizationMember.organization_id == organization_id)
            .order_by(OrganizationMember.organization_member_id)
        ).all()
    )


def add_member(db: Session, organization_id: int, email: str) -> OrganizationMember:
    _organization_or_404(db, organization_id)
    normalized_email = email.strip().lower()
    recruiter = db.scalar(
        select(Recruiter)
        .join(User, User.user_id == Recruiter.user_id)
        .where(func.lower(User.email) == normalized_email, User.user_type == "recruiter")
    )
    if recruiter is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Recruiter not found")
    existing = db.scalar(
        select(OrganizationMember).where(
            OrganizationMember.organization_id == organization_id,
            OrganizationMember.recruiter_id == recruiter.recruiter_id,
        )
    )
    if existing is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Recruiter is already a member")
    membership = OrganizationMember(
        organization_id=organization_id,
        recruiter_id=recruiter.recruiter_id,
        role="recruiter",
    )
    try:
        db.add(membership)
        db.commit()
        db.refresh(membership)
        return membership
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Recruiter is already a member") from exc
    except Exception:
        db.rollback()
        raise


def change_member_role(db: Session, organization_id: int, recruiter_id: int, role: str) -> OrganizationMember:
    membership = db.scalar(
        select(OrganizationMember).where(
            OrganizationMember.organization_id == organization_id,
            OrganizationMember.recruiter_id == recruiter_id,
        )
    )
    if membership is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Organization member not found")
    if membership.role == "admin" and role == "recruiter":
        admin_count = db.scalar(
            select(func.count(OrganizationMember.organization_member_id)).where(
                OrganizationMember.organization_id == organization_id,
                OrganizationMember.role == "admin",
            )
        )
        if admin_count <= 1:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Cannot demote the last organization admin")
    membership.role = role
    try:
        db.commit()
        db.refresh(membership)
        return membership
    except Exception:
        db.rollback()
        raise


def remove_member(db: Session, organization_id: int, recruiter_id: int) -> None:
    membership = db.scalar(
        select(OrganizationMember).where(
            OrganizationMember.organization_id == organization_id,
            OrganizationMember.recruiter_id == recruiter_id,
        )
    )
    if membership is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Organization member not found")
    if membership.role == "admin":
        admin_count = db.scalar(
            select(func.count(OrganizationMember.organization_member_id)).where(
                OrganizationMember.organization_id == organization_id,
                OrganizationMember.role == "admin",
            )
        )
        if admin_count <= 1:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Cannot remove the last organization admin")
    try:
        db.delete(membership)
        db.commit()
    except Exception:
        db.rollback()
        raise
