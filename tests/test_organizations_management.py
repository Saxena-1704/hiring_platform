"""Unit tests for organization management rules."""

import pytest
from fastapi import HTTPException

from app.core.dependencies import get_organization_member, require_roles
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.recruiter import Recruiter
from app.models.user import User
from app.schemas.organization import OrganizationCreate, OrganizationUpdate
from app.services.organization_service import (
    add_member,
    change_member_role,
    create_organization,
    list_organizations,
    remove_member,
    update_organization,
)


class Result:
    def __init__(self, values):
        self.values = values

    def all(self):
        return self.values


class OrganizationSession:
    def __init__(self, *, objects=None, scalar_values=None, list_values=None, organization=None):
        self.objects = list(objects or [])
        self.scalar_values = list(scalar_values or [])
        self.list_values = list_values or []
        self.organization = organization
        self.committed = False
        self.rolled_back = False
        self.deleted = None

    def add(self, obj):
        self.objects.append(obj)

    def flush(self):
        next_id = 1
        for obj in self.objects:
            if isinstance(obj, Organization) and obj.organization_id is None:
                obj.organization_id = next_id
                next_id += 1
            if isinstance(obj, OrganizationMember) and obj.organization_member_id is None:
                obj.organization_member_id = next_id
                next_id += 1

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True

    def refresh(self, _obj):
        pass

    def get(self, model, _identifier):
        return self.organization if model is Organization else None

    def scalar(self, _statement):
        return self.scalar_values.pop(0) if self.scalar_values else None

    def scalars(self, _statement):
        return Result(self.list_values)

    def delete(self, obj):
        self.deleted = obj


def recruiter_user(recruiter_id=1, user_id=1, user_type="recruiter"):
    return User(
        user_id=user_id,
        name="Recruiter",
        email=f"recruiter{user_id}@example.com",
        password_hash="unused",
        user_type=user_type,
        recruiter=Recruiter(recruiter_id=recruiter_id, user_id=user_id),
    )


def test_create_and_list_organizations_creates_admin_membership():
    user = recruiter_user()
    db = OrganizationSession()
    organization = create_organization(db, user, OrganizationCreate(name="Example Inc"))
    membership = next(obj for obj in db.objects if isinstance(obj, OrganizationMember))
    assert organization.name == "Example Inc"
    assert membership.role == "admin"
    assert membership.recruiter_id == user.recruiter.recruiter_id
    assert db.committed

    listed = list_organizations(
        OrganizationSession(list_values=[organization]),
        user,
    )
    assert listed == [organization]


def test_organization_names_are_case_insensitively_unique():
    user = recruiter_user()
    existing = Organization(organization_id=2, name="Org1", created_by=1)
    db = OrganizationSession(scalar_values=[existing])
    with pytest.raises(HTTPException) as error:
        create_organization(db, user, OrganizationCreate(name="org1"))
    assert error.value.status_code == 409
    assert "Organization name" in error.value.detail


def test_new_organization_creation_preserves_requested_case_and_id_semantics():
    user = recruiter_user()
    db = OrganizationSession()
    organization = create_organization(db, user, OrganizationCreate(name="Acme Corp"))
    assert organization.organization_id is not None
    assert organization.name == "Acme Corp"
    membership = next(obj for obj in db.objects if isinstance(obj, OrganizationMember))
    assert membership.organization_id == organization.organization_id


def test_member_detail_access_and_cross_organization_isolation():
    user = recruiter_user()
    organization = Organization(organization_id=10, name="Example", created_by=1)
    member = OrganizationMember(organization_id=10, recruiter_id=1, role="recruiter")
    db = OrganizationSession(organization=organization, scalar_values=[member])
    assert get_organization_member(10, current_user=user, db=db) is member

    denied = OrganizationSession(organization=organization, scalar_values=[None])
    with pytest.raises(HTTPException) as error:
        get_organization_member(11, current_user=user, db=denied)
    assert error.value.status_code == 403


def test_update_organization_details():
    organization = Organization(organization_id=10, name="Old", created_by=1)
    db = OrganizationSession(organization=organization)
    updated = update_organization(db, 10, OrganizationUpdate(name="New", industry="Technology"))
    assert updated.name == "New"
    assert updated.industry == "Technology"
    assert db.committed


def test_add_member_and_prevent_duplicate_membership():
    recruiter = Recruiter(recruiter_id=2, user_id=2)
    organization = Organization(organization_id=10, name="Example", created_by=1)
    db = OrganizationSession(organization=organization, scalar_values=[recruiter, None])
    member = add_member(db, 10, "new-recruiter@example.com")
    assert member.recruiter_id == 2
    assert member.role == "recruiter"

    duplicate = OrganizationMember(organization_id=10, recruiter_id=2, role="recruiter")
    duplicate_db = OrganizationSession(organization=organization, scalar_values=[recruiter, duplicate])
    with pytest.raises(HTTPException) as error:
        add_member(duplicate_db, 10, "new-recruiter@example.com")
    assert error.value.status_code == 409


def test_role_changes_and_last_admin_protection():
    membership = OrganizationMember(organization_id=10, recruiter_id=2, role="recruiter")
    db = OrganizationSession(scalar_values=[membership])
    changed = change_member_role(db, 10, 2, "admin")
    assert changed.role == "admin"

    last_admin = OrganizationMember(organization_id=10, recruiter_id=1, role="admin")
    demote_db = OrganizationSession(scalar_values=[last_admin, 1])
    with pytest.raises(HTTPException) as demote_error:
        change_member_role(demote_db, 10, 1, "recruiter")
    assert demote_error.value.status_code == 409


def test_remove_member_and_prevent_removing_last_admin():
    member = OrganizationMember(organization_id=10, recruiter_id=2, role="recruiter")
    db = OrganizationSession(scalar_values=[member])
    remove_member(db, 10, 2)
    assert db.deleted is member
    assert db.committed

    last_admin = OrganizationMember(organization_id=10, recruiter_id=1, role="admin")
    protected_db = OrganizationSession(scalar_values=[last_admin, 1])
    with pytest.raises(HTTPException) as error:
        remove_member(protected_db, 10, 1)
    assert error.value.status_code == 409


def test_candidates_are_rejected_from_organization_management():
    candidate = recruiter_user(user_id=3, user_type="candidate")
    with pytest.raises(HTTPException) as error:
        require_roles("recruiter")(candidate)
    assert error.value.status_code == 403
