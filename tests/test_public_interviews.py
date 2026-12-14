"""Tests for the no-account public practice interview flow."""

import asyncio
from datetime import datetime, timezone

import pytest
from fastapi import HTTPException

from app.config import Settings
from app.main import app
from app.models.ai_interviewer import AIInterviewer
from app.models.application import Application
from app.models.candidate import Candidate
from app.models.interview import Interview
from app.models.resume import Resume
from app.models.resume_parse_run import ResumeParseRun
from app.models.user import User
from app.schemas.interview import (
    CandidateContext,
    LiveKitStartResponse,
    QuestionPlan,
    QuestionPlanItem,
)
from app.schemas.resume import ParsedResume, PersonalInformation
from app.services import public_interview_service as service


NOW = datetime(2026, 12, 13, 12, tzinfo=timezone.utc)


def test_demo_interviewer_uses_one_follow_up() -> None:
    assert service.DEMO_INTERVIEWER_CONFIGURATION["max_follow_ups"] == 1


class Session:
    def __init__(self):
        self.added = []
        self.user_ids = 0
        self.candidate_ids = 0
        self.application_ids = 0
        self.interview_ids = 0

    def add(self, value):
        self.added.append(value)

    def flush(self):
        for value in self.added:
            if isinstance(value, User) and value.user_id is None:
                self.user_ids += 1
                value.user_id = self.user_ids
            if isinstance(value, Candidate) and value.candidate_id is None:
                self.candidate_ids += 1
                value.candidate_id = self.candidate_ids
            if isinstance(value, Application) and value.application_id is None:
                self.application_ids += 1
                value.application_id = self.application_ids
            if isinstance(value, Interview) and value.interview_id is None:
                self.interview_ids += 1
                value.interview_id = self.interview_ids

    def commit(self):
        self.flush()

    def rollback(self):
        pass

    def refresh(self, _value):
        pass


class FakeUpload:
    filename = "resume.pdf"

    async def read(self, _limit):
        return b"resume"


class FakeResumeService:
    async def upload(self, db, current_user, _upload):
        resume = Resume(
            resume_id=41,
            candidate_id=current_user.candidate.candidate_id,
            file_name="resume.pdf",
            file_url="stored/resume.pdf",
        )
        db.add(resume)
        return resume

    async def parse_existing_resume_async(self, db, resume, *, retry=False, suppress_errors=False):
        return self.parse_existing_resume(db, resume, retry=retry, suppress_errors=suppress_errors)

    def parse_existing_resume(self, db, resume, *, retry=False, suppress_errors=False):
        run = ResumeParseRun(
            parse_id=51,
            resume_id=resume.resume_id,
            status="completed",
            extracted_data=ParsedResume(
                personal_information=PersonalInformation(name="Ada Lovelace", email="ada@example.com"),
                skills=["Python", "FastAPI"],
                professional_summary="Backend engineer.",
            ).model_dump(mode="json"),
        )
        db.add(run)
        return run


def test_public_interview_route_is_registered_without_auth():
    paths = set(app.openapi()["paths"])
    assert "/public/interviews/start" in paths


def test_public_interview_rejects_invalid_duration_before_database_writes(monkeypatch):
    called = False

    def fake_context(_db):
        nonlocal called
        called = True

    monkeypatch.setattr(service, "ensure_demo_context", fake_context)
    with pytest.raises(HTTPException) as error:
        asyncio.run(
            service.start_public_interview(
                Session(),
                FakeUpload(),
                dispatch_client=object(),
                duration_minutes=1,
            )
        )
    assert error.value.status_code == 422
    assert called is False


def test_public_interview_builds_resume_plan_and_dispatch(monkeypatch):
    db = Session()
    demo = service.DemoContext(
        organization_id=1,
        job_id=2,
        job_title=service.DEMO_JOB_TITLE,
        job_description=service.DEMO_JOB_DESCRIPTION,
        interviewer=AIInterviewer(ai_interviewer_id=3, organization_id=1, name="Practice Interviewer"),
    )
    plan = QuestionPlan(
        questions=[
            QuestionPlanItem(
                question_id="q1",
                sequence=1,
                text="How did you build the FastAPI service on your resume?",
                source="ai_generated",
                competency="FastAPI",
                expected_answer_topics=["FastAPI"],
            )
        ]
    )
    captured = {}

    monkeypatch.setattr(service, "ensure_demo_context", lambda _db: demo)
    monkeypatch.setattr(service, "ResumeService", FakeResumeService)
    monkeypatch.setattr(service, "_candidate_context", lambda _db, _application: CandidateContext(skills=["Python"]))

    def fake_plan(config, interviewer):
        captured["config"] = config
        captured["interviewer"] = interviewer
        return plan

    async def fake_start(db, interview_id, candidate_id, dispatch_client, settings, now):
        captured["start"] = (interview_id, candidate_id, dispatch_client, settings, now)
        return LiveKitStartResponse(
            livekit_url="wss://example.livekit.cloud",
            room_name=f"interview-{interview_id}",
            participant_token="token",
        )

    monkeypatch.setattr(service, "_plan_interview", fake_plan)
    monkeypatch.setattr(service, "start_interview_for_candidate", fake_start)

    result = asyncio.run(
        service.start_public_interview(
            db,
            FakeUpload(),
            dispatch_client="dispatch-client",
            candidate_name="Ada",
            duration_minutes=20,
            settings=Settings(livekit_url="wss://example.livekit.cloud"),
            now=NOW,
        )
    )

    assert result.interview_id == 1
    assert result.room_name == "interview-1"
    assert result.question_count == 1
    assert captured["config"].recruiter_questions == []
    assert captured["config"].interview_type == "mixed"
    assert captured["config"].question_style == "simple"
    assert captured["config"].candidate_context.skills == ["Python"]
    assert captured["start"] == (1, 1, "dispatch-client", captured["start"][3], NOW)
    assert captured["start"][3].livekit_url == "wss://example.livekit.cloud"

    users = [value for value in db.added if isinstance(value, User)]
    candidates = [value for value in db.added if isinstance(value, Candidate)]
    applications = [value for value in db.added if isinstance(value, Application)]
    interviews = [value for value in db.added if isinstance(value, Interview)]
    assert users[0].name == "Ada"
    assert candidates[0].user is users[0]
    assert applications[0].status == "interview_scheduled"
    assert applications[0].resume_id == 41
    assert interviews[0].question_plan == plan.model_dump(mode="json")
