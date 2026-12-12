"""Application management business-rule tests."""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException

from app.main import app
from app.models.application import Application
from app.models.candidate import Candidate
from app.models.job import Job
from app.models.resume import Resume
from app.models.recruiter import Recruiter
from app.models.user import User
from app.schemas.application import ApplicationCreate, ApplicationStatusUpdate
from app.services import application_service as service
from app.services.resume_service import ResumeService


class Session:
    def __init__(self, values=None, application=None):
        self.values = list(values or [])
        self.application = application
        self.added = []
        self.committed = False
        self.deleted = None

    def scalar(self, _statement):
        return self.values.pop(0) if self.values else None

    def add(self, value):
        self.added.append(value)

    def flush(self):
        for value in self.added:
            if isinstance(value, Application):
                value.application_id = 1

    def commit(self):
        self.committed = True

    def rollback(self):
        pass

    def refresh(self, _value):
        pass

    def get(self, _model, _id):
        return self.application

    def delete(self, value):
        self.deleted = value


def recruiter():
    user = User(user_id=10, name="Recruiter", email="r@example.com", password_hash="x", user_type="recruiter")
    user.recruiter = Recruiter(recruiter_id=20, user_id=10)
    return user


def candidate(email="candidate@example.com", candidate_id=30):
    user = User(user_id=11, name="Candidate", email=email, password_hash="x", user_type="candidate")
    user.candidate = Candidate(candidate_id=candidate_id, user_id=11)
    return user


def test_application_routes_are_registered():
    paths = set(app.openapi()["paths"])
    assert "/organizations/{organization_id}/jobs/{job_id}/applications" in paths
    assert "/organizations/{organization_id}/jobs/{job_id}/applications/bulk" in paths
    assert "/applications/invitations/accept" in paths
    assert "/applications/{application_id}/resume" in paths


def test_recruiter_resume_access_requires_org_membership_and_attached_resume(monkeypatch):
    resume = Resume(resume_id=9, candidate_id=30, file_name="resume.pdf", file_url="resume.pdf")
    application = Application(application_id=1, resume_id=9, candidate_id=30)
    monkeypatch.setattr(service, "recruiter_application", lambda *_: application)
    db = Session(values=[resume])
    assert service.recruiter_application_resume(db, 1, 20) is resume

    no_resume = Application(application_id=2, resume_id=None, candidate_id=30)
    monkeypatch.setattr(service, "recruiter_application", lambda *_: no_resume)
    with pytest.raises(HTTPException) as missing:
        service.recruiter_application_resume(Session(), 2, 20)
    assert missing.value.status_code == 404


def test_cross_organization_and_candidate_resume_access_are_rejected(monkeypatch):
    monkeypatch.setattr(service, "recruiter_application", lambda *_: (_ for _ in ()).throw(HTTPException(status_code=404, detail="Application not found")))
    with pytest.raises(HTTPException) as cross_org:
        service.recruiter_application_resume(Session(), 99, 999)
    assert cross_org.value.status_code == 404

    candidate_user_obj = candidate()
    from app.core.dependencies import require_roles
    with pytest.raises(HTTPException) as candidate_error:
        require_roles("recruiter")(candidate_user_obj)
    assert candidate_error.value.status_code == 403


def test_registered_candidate_application_creates_invitation_until_resume_attached(monkeypatch):
    existing = candidate()
    monkeypatch.setattr(service, "_job_or_404", lambda *_: Job(job_id=4, organization_id=2))
    monkeypatch.setattr(service, "_candidate_by_email", lambda *_: existing.candidate)
    monkeypatch.setattr(service, "_duplicate", lambda *_: False)
    db = Session()
    application, token = service.create_application(db, 2, 4, ApplicationCreate(candidate_email=existing.email))
    assert application.candidate_id is None
    assert application.status == "invited"
    assert token and application.invitation_token_hash != token
    assert db.committed


def test_recruiter_cannot_attach_resume_during_invite(monkeypatch):
    existing = candidate()
    monkeypatch.setattr(service, "_job_or_404", lambda *_: Job(job_id=4, organization_id=2))
    monkeypatch.setattr(service, "_candidate_by_email", lambda *_: existing.candidate)
    monkeypatch.setattr(service, "_duplicate", lambda *_: False)
    with pytest.raises(HTTPException) as error:
        service.create_application(Session(), 2, 4, ApplicationCreate(candidate_email=existing.email, resume_id=9))
    assert error.value.status_code == 400
    assert "attach their own resume" in error.value.detail


def test_unregistered_candidate_gets_hashed_single_use_invitation(monkeypatch):
    monkeypatch.setattr(service, "_job_or_404", lambda *_: Job(job_id=4, organization_id=2))
    monkeypatch.setattr(service, "_candidate_by_email", lambda *_: None)
    monkeypatch.setattr(service, "_duplicate", lambda *_: False)
    db = Session()
    application, token = service.create_application(db, 2, 4, ApplicationCreate(candidate_email="new@example.com"))
    assert application.candidate_id is None
    assert application.status == "invited"
    assert token and application.invitation_token_hash != token
    assert db.committed


def test_duplicate_applications_are_rejected(monkeypatch):
    monkeypatch.setattr(service, "_job_or_404", lambda *_: Job(job_id=4, organization_id=2))
    monkeypatch.setattr(service, "_candidate_by_email", lambda *_: None)
    monkeypatch.setattr(service, "_duplicate", lambda *_: True)
    with pytest.raises(HTTPException) as error:
        service.create_application(Session(), 2, 4, ApplicationCreate(candidate_email="new@example.com"))
    assert error.value.status_code == 409


def test_bulk_creation_returns_per_candidate_results(monkeypatch):
    created = Application(application_id=1, job_id=4, invited_email="ok@example.com", status="invited")
    calls = iter([(created, "raw-token"), HTTPException(status_code=409, detail="duplicate")])
    monkeypatch.setattr(service, "_job_or_404", lambda *_: Job(job_id=4, organization_id=2))

    def fake_create(*_args):
        result = next(calls)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(service, "create_application", fake_create)
    results = service.create_bulk_applications(
        Session(), 2, 4,
        [ApplicationCreate(candidate_email="ok@example.com"), ApplicationCreate(candidate_email="duplicate@example.com")],
    )
    assert results[0]["application"].invitation_token == "raw-token"
    assert results[1]["error"] == "duplicate"


def test_invitation_acceptance_checks_email_expiry_single_use_and_resume_ownership(monkeypatch):
    resume = Resume(resume_id=9, candidate_id=30, file_name="resume.pdf", file_url="resume.pdf")
    parsed = []
    monkeypatch.setattr(ResumeService, "parse_existing_resume", lambda _self, _db, r, **_kwargs: parsed.append(r.resume_id))
    application = Application(application_id=1, invited_email="new@example.com", status="invited", invitation_token_hash=service._token_hash("secret-token"), invitation_expiry=datetime.now(timezone.utc) + timedelta(hours=1))
    db = Session(values=[application, resume])
    accepted = service.accept_invitation(db, candidate("new@example.com", 30), "secret-token", 9)
    assert accepted.candidate_id == 30
    assert accepted.resume_id == 9
    assert accepted.status == "applied"
    assert accepted.invitation_token_hash is None
    assert parsed == [9]

    expired = Application(application_id=2, invited_email="new@example.com", status="invited", invitation_token_hash=service._token_hash("expired-token"), invitation_expiry=datetime.now(timezone.utc) - timedelta(seconds=1))
    with pytest.raises(HTTPException) as error:
        service.accept_invitation(Session(values=[expired, resume]), candidate("new@example.com", 30), "expired-token", 9)
    assert error.value.status_code == 400

    mismatch = Application(application_id=3, invited_email="other@example.com", status="invited", invitation_token_hash=service._token_hash("mismatch-token"), invitation_expiry=datetime.now(timezone.utc) + timedelta(hours=1))
    with pytest.raises(HTTPException) as error:
        service.accept_invitation(Session(values=[mismatch, resume]), candidate("new@example.com", 30), "mismatch-token", 9)
    assert error.value.status_code == 403

    wrong_owner = Application(application_id=4, invited_email="new@example.com", status="invited", invitation_token_hash=service._token_hash("owner-token"), invitation_expiry=datetime.now(timezone.utc) + timedelta(hours=1))
    with pytest.raises(HTTPException) as error:
        service.accept_invitation(Session(values=[wrong_owner, None]), candidate("new@example.com", 30), "owner-token", 999)
    assert error.value.status_code == 400


@pytest.mark.parametrize(("current", "target", "resume_id"), [("applied", "screening", 9), ("screening", "shortlisted", 9), ("interview_completed", "selected", 9)])
def test_valid_application_status_transitions(current, target, resume_id):
    application = Application(application_id=1, status=current, resume_id=resume_id, candidate_id=30)
    result = service.update_application_status(Session(application=application), 1, ApplicationStatusUpdate(status=target))
    assert result.status == target


def test_invited_cannot_advance_without_accepting_resume():
    application = Application(application_id=1, status="invited", resume_id=None)
    with pytest.raises(HTTPException) as error:
        service.update_application_status(Session(application=application), 1, ApplicationStatusUpdate(status="applied"))
    assert error.value.status_code == 409


def test_invalid_application_status_transition_is_rejected():
    application = Application(application_id=1, status="selected")
    with pytest.raises(HTTPException) as error:
        service.update_application_status(Session(application=application), 1, ApplicationStatusUpdate(status="rejected"))
    assert error.value.status_code == 409
