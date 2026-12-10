"""Job management business-rule tests."""

import pytest
from fastapi import HTTPException

from app.core.dependencies import require_roles
from app.models.job import Job
from app.models.organization_member import OrganizationMember
from app.models.recruiter import Recruiter
from app.models.user import User
from app.schemas.job import JobCreate, JobStatusUpdate, JobUpdate
from app.services.job_service import (
    change_job_status,
    create_job,
    delete_job,
    get_job,
    list_jobs,
    update_job,
)


class Result:
    def __init__(self, values):
        self.values = values

    def all(self):
        return self.values


class JobSession:
    def __init__(self, *, scalar_values=None, list_values=None):
        self.scalar_values = list(scalar_values or [])
        self.list_values = list_values or []
        self.objects = []
        self.committed = False
        self.rolled_back = False
        self.deleted = None

    def add(self, obj):
        self.objects.append(obj)

    def flush(self):
        for obj in self.objects:
            if isinstance(obj, Job) and obj.job_id is None:
                obj.job_id = 100

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True

    def refresh(self, _obj):
        pass

    def scalar(self, _statement):
        return self.scalar_values.pop(0) if self.scalar_values else None

    def scalars(self, _statement):
        return Result(self.list_values)

    def delete(self, obj):
        self.deleted = obj


def recruiter_user(recruiter_id=7, user_id=7, user_type="recruiter"):
    return User(
        user_id=user_id,
        name="Recruiter",
        email=f"recruiter{user_id}@example.com",
        password_hash="unused",
        user_type=user_type,
        recruiter=Recruiter(recruiter_id=recruiter_id, user_id=user_id),
    )


def member(organization_id=10, recruiter_id=7, role="recruiter"):
    return OrganizationMember(
        organization_id=organization_id,
        recruiter_id=recruiter_id,
        role=role,
    )


def job(status="draft", created_by=7, organization_id=10, job_id=100):
    return Job(
        job_id=job_id,
        organization_id=organization_id,
        created_by=created_by,
        title="Backend Engineer",
        status=status,
    )


def test_job_creation_assigns_authenticated_recruiter_and_defaults_draft():
    db = JobSession()
    created = create_job(
        db,
        10,
        recruiter_user(recruiter_id=7),
        member(organization_id=10, recruiter_id=7),
        JobCreate(title=" Backend Engineer ", requirements={"python": True}),
    )
    assert created.job_id == 100
    assert created.organization_id == 10
    assert created.created_by == 7
    assert created.title == "Backend Engineer"
    assert created.status == "draft"
    assert created.requirements == {"python": True}
    assert db.committed


def test_job_listing_and_retrieval_are_organization_scoped():
    first = job(job_id=1)
    second = job(job_id=2)
    assert list_jobs(JobSession(list_values=[first, second]), 10) == [first, second]
    assert get_job(JobSession(scalar_values=[first]), 10, 1) is first

    with pytest.raises(HTTPException) as error:
        get_job(JobSession(scalar_values=[None]), 11, 1)
    assert error.value.status_code == 404


def test_job_update_and_closed_job_edit_protection():
    draft = job(status="draft")
    db = JobSession(scalar_values=[draft])
    updated = update_job(db, 10, 100, JobUpdate(title="Senior Backend Engineer", description="Build APIs"))
    assert updated.title == "Senior Backend Engineer"
    assert updated.description == "Build APIs"
    assert db.committed

    with pytest.raises(HTTPException) as error:
        update_job(JobSession(scalar_values=[job(status="closed")]), 10, 100, JobUpdate(title="Changed"))
    assert error.value.status_code == 409


def test_only_draft_jobs_can_be_deleted_and_creator_or_admin_is_required():
    creator = recruiter_user(recruiter_id=7)
    draft = job(status="draft", created_by=7)
    db = JobSession(scalar_values=[draft])
    delete_job(db, 10, 100, creator, member(role="recruiter"))
    assert db.deleted is draft
    assert db.committed

    with pytest.raises(HTTPException) as not_creator:
        delete_job(
            JobSession(scalar_values=[job(status="draft", created_by=8)]),
            10,
            100,
            creator,
            member(role="recruiter"),
        )
    assert not_creator.value.status_code == 403

    admin_db = JobSession(scalar_values=[job(status="draft", created_by=8)])
    delete_job(admin_db, 10, 100, creator, member(role="admin"))
    assert admin_db.committed

    with pytest.raises(HTTPException) as active_error:
        delete_job(JobSession(scalar_values=[job(status="active")]), 10, 100, creator, member())
    assert active_error.value.status_code == 409


@pytest.mark.parametrize(
    ("current", "target"),
    [("draft", "active"), ("active", "paused"), ("active", "closed"), ("paused", "active"), ("paused", "closed")],
)
def test_valid_job_status_transitions(current, target):
    current_job = job(status=current)
    changed = change_job_status(JobSession(scalar_values=[current_job]), 10, 100, JobStatusUpdate(status=target))
    assert changed.status == target


@pytest.mark.parametrize(
    ("current", "target"),
    [("draft", "paused"), ("draft", "closed"), ("active", "draft"), ("paused", "draft"), ("closed", "active"), ("closed", "paused")],
)
def test_invalid_job_status_transitions(current, target):
    with pytest.raises(HTTPException) as error:
        change_job_status(JobSession(scalar_values=[job(status=current)]), 10, 100, JobStatusUpdate(status=target))
    assert error.value.status_code == 409


def test_membership_mismatch_and_candidate_access_are_rejected():
    with pytest.raises(HTTPException) as membership_error:
        create_job(
            JobSession(),
            10,
            recruiter_user(recruiter_id=7),
            member(organization_id=11, recruiter_id=7),
            JobCreate(title="Unauthorized"),
        )
    assert membership_error.value.status_code == 403

    candidate = recruiter_user(user_id=2, recruiter_id=2, user_type="candidate")
    with pytest.raises(HTTPException) as candidate_error:
        require_roles("recruiter")(candidate)
    assert candidate_error.value.status_code == 403
