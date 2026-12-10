"""Authentication and registration business logic."""

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.security import create_access_token, hash_password, verify_password
from app.models.candidate import Candidate
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.recruiter import Recruiter
from app.models.user import User
from app.schemas.user import CandidateRegistration, LoginRequest, RecruiterRegistration


def _normalized_email(email: str) -> str:
    return email.strip().lower()


def _duplicate_email() -> HTTPException:
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email is already registered")


def _duplicate_organization_name() -> HTTPException:
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Organization name is already registered")


def register_recruiter(db: Session, data: RecruiterRegistration) -> User:
    """Create a recruiter, optionally its organization and admin membership atomically."""
    email = _normalized_email(str(data.email))
    try:
        if db.scalar(select(User).where(User.email == email)):
            raise _duplicate_email()

        user = User(
            name=data.name.strip(),
            email=email,
            password_hash=hash_password(data.password),
            user_type="recruiter",
        )
        db.add(user)
        db.flush()

        recruiter = Recruiter(user_id=user.user_id, designation=data.designation)
        db.add(recruiter)
        db.flush()

        if data.organization is not None:
            organization_name = data.organization.name.strip()
            if db.scalar(
                select(Organization).where(func.lower(Organization.name) == organization_name.lower())
            ):
                raise _duplicate_organization_name()
            organization = Organization(
                name=organization_name,
                website=data.organization.website,
                industry=data.organization.industry,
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
        db.refresh(user)
        return user
    except HTTPException:
        db.rollback()
        raise
    except IntegrityError as exc:
        db.rollback()
        if "uq_organizations_name_lower" in str(exc.orig):
            raise _duplicate_organization_name() from exc
        raise _duplicate_email() from exc
    except Exception:
        db.rollback()
        raise


def register_candidate(db: Session, data: CandidateRegistration) -> User:
    """Create a candidate and profile atomically."""
    email = _normalized_email(str(data.email))
    try:
        if db.scalar(select(User).where(User.email == email)):
            raise _duplicate_email()

        user = User(
            name=data.name.strip(),
            email=email,
            password_hash=hash_password(data.password),
            user_type="candidate",
        )
        db.add(user)
        db.flush()
        db.add(
            Candidate(
                user_id=user.user_id,
                phone=data.phone,
                university=data.university,
                degree=data.degree,
                graduation_year=data.graduation_year,
            )
        )
        db.commit()
        db.refresh(user)
        return user
    except HTTPException:
        db.rollback()
        raise
    except IntegrityError as exc:
        db.rollback()
        raise _duplicate_email() from exc
    except Exception:
        db.rollback()
        raise


def authenticate_user(db: Session, data: LoginRequest) -> str:
    """Validate credentials and return a signed access token."""
    email = _normalized_email(str(data.email))
    user = db.scalar(select(User).where(User.email == email))
    if user is None or not verify_password(data.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if user.is_active is False:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="User account is inactive")
    return create_access_token(user.user_id, user.user_type)
