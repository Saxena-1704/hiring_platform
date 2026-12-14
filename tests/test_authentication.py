"""Unit tests for authentication and authorization behavior."""

import pytest
from fastapi import HTTPException

from app.config import get_settings
from app.core.dependencies import get_organization_member, require_roles
from app.core.security import (
    create_access_token,
    decode_access_token,
    hash_password,
    revoke_access_token,
    verify_password,
)
from app.models.candidate import Candidate
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.recruiter import Recruiter
from app.models.user import User
from app.schemas.user import CandidateRegistration, LoginRequest, RecruiterRegistration
from app.services.auth_service import authenticate_user, register_candidate, register_recruiter


class FakeSession:
    def __init__(self, users: list[User] | None = None, scalar_values: list[object] | None = None) -> None:
        self.users = list(users or [])
        self.objects: list[object] = list(self.users)
        self.scalar_values = list(scalar_values or [])
        self.committed = False
        self.rolled_back = False

    def scalar(self, _statement):
        if self.scalar_values:
            return self.scalar_values.pop(0)
        return self.users[0] if self.users else None

    def add(self, obj) -> None:
        self.objects.append(obj)

    def flush(self) -> None:
        counters = {User: 1, Recruiter: 1, Candidate: 1, Organization: 1, OrganizationMember: 1}
        for obj in self.objects:
            if type(obj) in counters:
                key = next(name for name in obj.__mapper__.primary_key[0].table.primary_key.columns.keys())
                if getattr(obj, key, None) is None:
                    setattr(obj, key, counters[type(obj)])
                    counters[type(obj)] += 1

    def commit(self) -> None:
        self.committed = True

    def rollback(self) -> None:
        self.rolled_back = True

    def refresh(self, _obj) -> None:
        pass


class MembershipSession:
    def __init__(self, membership: OrganizationMember | None) -> None:
        self.membership = membership

    def get(self, _model, _identifier):
        return object()

    def scalar(self, _statement):
        return self.membership


@pytest.fixture(autouse=True)
def jwt_settings(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "jwt_secret_key", "unit-test-secret")


def test_password_hashing_and_verification() -> None:
    password_hash = hash_password("correct horse battery staple")
    assert password_hash.startswith("$2")
    assert verify_password("correct horse battery staple", password_hash)
    assert not verify_password("wrong password", password_hash)


def test_recruiter_registration_creates_profile_and_admin_organization() -> None:
    db = FakeSession()
    user = register_recruiter(
        db,
        RecruiterRegistration(
            name="Recruiter",
            email="recruiter@example.com",
            password="correct-password",
            designation="Hiring Manager",
            organization={"name": "Example Inc", "industry": "Technology"},
        ),
    )

    recruiter = next(obj for obj in db.objects if isinstance(obj, Recruiter))
    organization = next(obj for obj in db.objects if isinstance(obj, Organization))
    membership = next(obj for obj in db.objects if isinstance(obj, OrganizationMember))
    assert user.user_type == "recruiter"
    assert verify_password("correct-password", user.password_hash)
    assert recruiter.user_id == user.user_id
    assert organization.created_by == recruiter.recruiter_id
    assert membership.role == "admin"
    assert db.committed


def test_recruiter_registration_does_not_join_existing_organization_by_name() -> None:
    existing_organization = Organization(organization_id=2, name="Org1", created_by=1)
    db = FakeSession(scalar_values=[None, existing_organization])
    with pytest.raises(HTTPException) as error:
        register_recruiter(
            db,
            RecruiterRegistration(
                name="New Recruiter",
                email="new-recruiter@example.com",
                password="password-123",
                organization={"name": "org1"},
            ),
        )
    assert error.value.status_code == 409
    assert "Organization name" in error.value.detail
    assert db.rolled_back


def test_candidate_registration_creates_profile() -> None:
    db = FakeSession()
    user = register_candidate(
        db,
        CandidateRegistration(
            name="Candidate",
            email="candidate@example.com",
            password="candidate-password",
            university="Example University",
        ),
    )
    candidate = next(obj for obj in db.objects if isinstance(obj, Candidate))
    assert user.user_type == "candidate"
    assert candidate.user_id == user.user_id
    assert candidate.university == "Example University"


def test_duplicate_email_is_rejected() -> None:
    existing = User(
        user_id=1,
        name="Existing",
        email="existing@example.com",
        password_hash=hash_password("password"),
        user_type="candidate",
    )
    db = FakeSession([existing])
    with pytest.raises(HTTPException) as error:
        register_candidate(
            db,
            CandidateRegistration(name="Duplicate", email="existing@example.com", password="password"),
        )
    assert error.value.status_code == 409
    assert db.rolled_back


def test_login_returns_token_and_rejects_invalid_credentials(db_session) -> None:
    user = User(
        user_id=7,
        name="Candidate",
        email="candidate@example.com",
        password_hash=hash_password("candidate-password"),
        user_type="candidate",
    )
    db = FakeSession([user])
    token = authenticate_user(db, LoginRequest(email=user.email, password="candidate-password"))
    db_session.add(user)
    db_session.commit()
    assert decode_access_token(token, db=db_session)["sub"] == "7"
    with pytest.raises(HTTPException) as error:
        authenticate_user(db, LoginRequest(email=user.email, password="wrong-password"))
    assert error.value.status_code == 401


def test_logout_revokes_token(db_session) -> None:
    db_session.add(User(user_id=12, name="Recruiter", email="r12@example.com", password_hash=hash_password("pw"), user_type="recruiter"))
    db_session.commit()
    token = create_access_token(12, "recruiter")
    assert decode_access_token(token, db=db_session)["sub"] == "12"
    revoke_access_token(token, db_session)
    with pytest.raises(HTTPException) as error:
        decode_access_token(token, db=db_session)
    assert error.value.status_code == 401


def test_role_authorization_and_organization_isolation() -> None:
    recruiter = User(
        user_id=1,
        name="Recruiter",
        email="recruiter@example.com",
        password_hash="unused",
        user_type="recruiter",
        recruiter=Recruiter(recruiter_id=9, user_id=1),
    )
    candidate = User(
        user_id=2,
        name="Candidate",
        email="candidate@example.com",
        password_hash="unused",
        user_type="candidate",
    )
    assert require_roles("recruiter")(recruiter) is recruiter
    with pytest.raises(HTTPException) as role_error:
        require_roles("recruiter")(candidate)
    assert role_error.value.status_code == 403

    membership = OrganizationMember(organization_id=10, recruiter_id=9, role="recruiter")
    assert get_organization_member(10, current_user=recruiter, db=MembershipSession(membership)) is membership
    with pytest.raises(HTTPException) as isolation_error:
        get_organization_member(11, current_user=recruiter, db=MembershipSession(None))
    assert isolation_error.value.status_code == 403
