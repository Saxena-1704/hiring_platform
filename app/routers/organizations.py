"""Organization management routes."""

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.orm import Session

from app.core.dependencies import get_current_user, get_organization_member, require_organization_admin, require_roles
from app.database import get_db
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.user import User
from app.schemas.organization import (
    AddOrganizationMember,
    OrganizationCreate,
    OrganizationDetailResponse,
    OrganizationMemberResponse,
    OrganizationMemberRoleUpdate,
    OrganizationResponse,
    OrganizationUpdate,
)
from app.services.organization_service import (
    add_member,
    change_member_role,
    create_organization,
    get_organization,
    list_members,
    list_organizations,
    remove_member,
    update_organization,
)


router = APIRouter(prefix="/organizations", tags=["organizations"])


@router.post("", response_model=OrganizationResponse, status_code=status.HTTP_201_CREATED)
def create(
    data: OrganizationCreate,
    current_user: User = Depends(require_roles("recruiter")),
    db: Session = Depends(get_db),
) -> Organization:
    return create_organization(db, current_user, data)


@router.get("", response_model=list[OrganizationResponse])
def list_mine(
    current_user: User = Depends(require_roles("recruiter")),
    db: Session = Depends(get_db),
) -> list[Organization]:
    return list_organizations(db, current_user)


@router.get("/{organization_id}", response_model=OrganizationDetailResponse)
def details(
    organization_id: int,
    _membership: OrganizationMember = Depends(get_organization_member),
    db: Session = Depends(get_db),
) -> Organization:
    organization = get_organization(db, organization_id)
    organization.members = list_members(db, organization_id)
    return organization


@router.patch("/{organization_id}", response_model=OrganizationResponse)
def update(
    organization_id: int,
    data: OrganizationUpdate,
    _membership: OrganizationMember = Depends(require_organization_admin),
    db: Session = Depends(get_db),
) -> Organization:
    return update_organization(db, organization_id, data)


@router.get("/{organization_id}/members", response_model=list[OrganizationMemberResponse])
def members(
    organization_id: int,
    _membership: OrganizationMember = Depends(get_organization_member),
    db: Session = Depends(get_db),
) -> list[OrganizationMember]:
    return list_members(db, organization_id)


@router.post("/{organization_id}/members", response_model=OrganizationMemberResponse, status_code=status.HTTP_201_CREATED)
def add(
    organization_id: int,
    data: AddOrganizationMember,
    _membership: OrganizationMember = Depends(require_organization_admin),
    db: Session = Depends(get_db),
) -> OrganizationMember:
    return add_member(db, organization_id, str(data.email))


@router.patch("/{organization_id}/members/{recruiter_id}", response_model=OrganizationMemberResponse)
def change_role(
    organization_id: int,
    recruiter_id: int,
    data: OrganizationMemberRoleUpdate,
    _membership: OrganizationMember = Depends(require_organization_admin),
    db: Session = Depends(get_db),
) -> OrganizationMember:
    return change_member_role(db, organization_id, recruiter_id, data.role)


@router.delete("/{organization_id}/members/{recruiter_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove(
    organization_id: int,
    recruiter_id: int,
    _membership: OrganizationMember = Depends(require_organization_admin),
    db: Session = Depends(get_db),
) -> Response:
    remove_member(db, organization_id, recruiter_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
