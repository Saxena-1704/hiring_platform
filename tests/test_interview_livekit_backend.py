"""Focused tests for interview scheduling and backend LiveKit orchestration."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.config import Settings
from app.models.ai_interviewer import AIInterviewer
from app.models.application import Application
from app.models.candidate import Candidate
from app.models.interview import Interview
from app.models.job import Job
from app.models.recruiter import Recruiter
from app.models.user import User
from app.schemas.interview import InterviewScheduleRequest
from app.services.interview_service import (
    DispatchRejected,
    candidate_identity,
    handle_candidate_join,
    schedule_interview,
    start_candidate_interview,
    start_interview_for_candidate,
)


NOW = datetime(2026, 12, 4, 12, tzinfo=timezone.utc)


class FakeDB:
    def __init__(self, *objects):
        self.objects = list(objects)
        self.scalar_sequence = list(objects)
        self.added = []
        self.commits = 0
        self.locked = False

    def scalar(self, statement):
        # Track only actual row-lock acquisitions.
        sql = str(statement)
        if getattr(statement, "_for_update_arg", None) is not None or "FOR UPDATE" in sql.upper():
            self.locked = True
        if self.scalar_sequence:
            return self.scalar_sequence.pop(0)
        return self.objects[0] if self.objects else None

    def scalars(self, _statement):
        return self

    def all(self):
        return []

    def add(self, value):
        self.added.append(value)

    def flush(self):
        for value in self.added:
            if isinstance(value, Interview) and value.interview_id is None:
                value.interview_id = 99

    def commit(self):
        self.commits += 1
        self.locked = False

    def rollback(self):
        self.locked = False

    def refresh(self, _value):
        pass


def recruiter_user() -> User:
    user = User(user_id=1, name="Recruiter", email="r@example.com", password_hash="x", user_type="recruiter")
    user.recruiter = Recruiter(recruiter_id=7, user_id=1)
    return user


def candidate_user(candidate_id: int = 12) -> User:
    user = User(user_id=2, name="Candidate", email="c@example.com", password_hash="x", user_type="candidate")
    user.candidate = Candidate(candidate_id=candidate_id, user_id=2)
    return user


def scheduled_interview(state="none") -> Interview:
    application = Application(application_id=10, candidate_id=12, status="interview_scheduled")
    interview = Interview(
        interview_id=99,
        application_id=10,
        ai_interviewer_id=5,
        scheduled_at=NOW,
        duration_minutes=30,
        status="scheduled",
        question_plan={
            "questions": [
                {
                    "question_id": "q1",
                    "sequence": 1,
                    "text": "Describe a production incident.",
                    "source": "recruiter",
                    "competency": "reliability",
                    "expected_answer_topics": ["diagnosis"],
                    "evaluation_criteria": [],
                }
            ]
        },
        livekit_dispatch_state=state,
        livekit_room_name="interview-99",
    )
    interview.application = application
    return interview


def settings(**overrides) -> Settings:
    return Settings(
        livekit_url="wss://example.livekit.cloud",
        livekit_api_key="key",
        livekit_api_secret="secret",
        livekit_agent_name="hiring-interviewer",
        **overrides,
    )


class DispatchClient:
    def __init__(self, listed=None, created=None, error=None, agent_is_present=True):
        self.listed = listed or []
        self.created = created or SimpleNamespace(id="dispatch-1")
        self.error = error
        self.agent_is_present = agent_is_present
        self.create_calls = 0
        self.delete_calls = []

    async def list_dispatch(self, _room_name):
        if self.error:
            raise self.error
        return self.listed

    async def create_dispatch(self, **kwargs):
        self.create_calls += 1
        return self.created

    async def agent_present(self, _room_name):
        return self.agent_is_present

    async def delete_dispatch(self, *, dispatch_id, room_name):
        self.delete_calls.append((dispatch_id, room_name))


def test_schedule_finalizes_plan_and_application_status():
    job = Job(job_id=4, organization_id=8, title="Backend Engineer", description="Build APIs", requirements={"skills": ["Python"]})
    application = Application(application_id=10, job_id=4, candidate_id=22, resume_id=9, status="shortlisted")
    application.job = job
    application.interview = None
    interviewer = AIInterviewer(ai_interviewer_id=5, organization_id=8, is_active=True)
    db = FakeDB(application, interviewer)

    result = schedule_interview(
        db,
        10,
        recruiter_user(),
        InterviewScheduleRequest(
            ai_interviewer_id=5,
            scheduled_at=NOW,
            duration_minutes=30,
            interview_type="technical",
            recruiter_questions=["Describe a production incident."],
            topics=["distributed systems"],
        ),
    )

    assert result.question_plan["questions"][0]["source"] == "recruiter"
    assert result.duration_minutes == 30
    assert application.status == "interview_scheduled"


def test_candidate_authorization_and_unstartable_status_are_rejected():
    with pytest.raises(HTTPException) as unauthorized:
        import asyncio
        asyncio.run(start_candidate_interview(FakeDB(), 99, recruiter_user(), DispatchClient(), settings(), NOW))
    assert unauthorized.value.status_code == 403

    interview = scheduled_interview()
    interview.status = "completed"
    with pytest.raises(HTTPException) as not_startable:
        import asyncio
        asyncio.run(start_candidate_interview(FakeDB(interview), 99, candidate_user(), DispatchClient(), settings(), NOW))
    assert not_startable.value.status_code == 409


def test_start_creates_room_dispatch_and_least_privilege_token():
    import asyncio
    interview = scheduled_interview()
    client = DispatchClient()
    response = asyncio.run(start_candidate_interview(FakeDB(interview), 99, candidate_user(), client, settings(), NOW))

    assert response.room_name == "interview-99"
    assert response.livekit_url.startswith("wss://")
    assert response.participant_token
    assert client.create_calls == 1
    assert interview.livekit_dispatch_state == "created"
    assert interview.livekit_dispatch_id == "dispatch-1"


def test_dev_bypass_allows_start_outside_window():
    import asyncio

    interview = scheduled_interview()
    interview.scheduled_at = NOW - timedelta(days=1)
    client = DispatchClient()
    response = asyncio.run(
        start_candidate_interview(
            FakeDB(interview),
            99,
            candidate_user(),
            client,
            settings(livekit_dev_bypass_start_window=True),
            NOW,
        )
    )

    assert response.room_name == "interview-99"
    assert client.create_calls == 1


def test_repeated_start_reuses_created_dispatch_without_create():
    import asyncio
    interview = scheduled_interview(state="created")
    interview.livekit_dispatch_id = "dispatch-existing"
    client = DispatchClient()
    asyncio.run(start_candidate_interview(FakeDB(interview), 99, candidate_user(), client, settings(), NOW))
    assert client.create_calls == 0


def test_in_progress_reconnect_replaces_dispatch_when_agent_is_absent():
    import asyncio

    interview = scheduled_interview(state="created")
    interview.status = "in_progress"
    interview.livekit_dispatch_id = "dispatch-old"
    client = DispatchClient(
        created=SimpleNamespace(id="dispatch-new"),
        agent_is_present=False,
    )

    asyncio.run(start_candidate_interview(FakeDB(interview), 99, candidate_user(), client, settings(), NOW))

    assert client.delete_calls == [("dispatch-old", "interview-99")]
    assert client.create_calls == 1
    assert interview.livekit_dispatch_state == "created"
    assert interview.livekit_dispatch_id == "dispatch-new"


def test_dev_reconnect_does_not_require_join_webhook_status_transition():
    import asyncio

    interview = scheduled_interview(state="created")
    interview.livekit_dispatch_id = "dispatch-old"
    client = DispatchClient(
        created=SimpleNamespace(id="dispatch-new"),
        agent_is_present=False,
    )

    asyncio.run(
        start_candidate_interview(
            FakeDB(interview),
            99,
            candidate_user(),
            client,
            settings(livekit_dev_allow_reconnect=True),
            NOW,
        )
    )

    assert client.delete_calls == [("dispatch-old", "interview-99")]
    assert client.create_calls == 1


def test_dev_force_new_dispatch_replaces_active_dispatch_on_every_start():
    import asyncio

    interview = scheduled_interview(state="created")
    interview.livekit_dispatch_id = "dispatch-old"
    client = DispatchClient(
        created=SimpleNamespace(id="dispatch-new"),
        agent_is_present=False,
    )

    asyncio.run(
        start_candidate_interview(
            FakeDB(interview),
            99,
            candidate_user(),
            client,
            settings(livekit_dev_force_new_dispatch=True),
            NOW,
        )
    )

    assert client.delete_calls == [("dispatch-old", "interview-99")]
    assert client.create_calls == 1
    assert interview.livekit_dispatch_id == "dispatch-new"


def test_ambiguous_dispatch_becomes_unknown_and_empty_reconciliation_does_not_create():
    import asyncio
    interview = scheduled_interview()
    first = DispatchClient(error=RuntimeError("timeout"))
    with pytest.raises(HTTPException) as first_error:
        asyncio.run(start_candidate_interview(FakeDB(interview), 99, candidate_user(), first, settings(), NOW))
    assert first_error.value.status_code == 503
    assert interview.livekit_dispatch_state == "unknown"

    second = DispatchClient()
    with pytest.raises(HTTPException) as second_error:
        asyncio.run(start_candidate_interview(FakeDB(interview), 99, candidate_user(), second, settings(), NOW))
    assert second_error.value.status_code == 503
    assert second.create_calls == 0


def test_join_webhook_transition_is_candidate_only_and_idempotent():
    interview = scheduled_interview(state="created")
    db = FakeDB(interview)
    identity = candidate_identity(12, 99)
    assert handle_candidate_join(db, "interview-99", identity, NOW)
    assert interview.status == "in_progress"
    started_at = interview.started_at
    assert not handle_candidate_join(db, "interview-99", identity, NOW + timedelta(seconds=1))
    assert interview.started_at == started_at

    interview.status = "scheduled"
    assert not handle_candidate_join(db, "interview-99", "agent-identity", NOW)


def test_no_livekit_network_call_happens_while_db_row_lock_is_held() -> None:
    import asyncio
    interview = scheduled_interview()
    interview.livekit_dispatch_state = "none"

    class GuardedClient:
        def __init__(self):
            self.calls_while_locked: list[str] = []

        async def list_dispatch(self, _room_name):
            if db.locked:
                self.calls_while_locked.append("list_dispatch")
            return []

        async def create_dispatch(self, agent_name, room, metadata):
            if db.locked:
                self.calls_while_locked.append("create_dispatch")
            return SimpleNamespace(id="dispatch-1", room=room, agent_name=agent_name, metadata=metadata)

        async def agent_present(self, _room_name):
            if db.locked:
                self.calls_while_locked.append("agent_present")
            return False

        async def delete_dispatch(self, *, dispatch_id: str, room_name: str):
            if db.locked:
                self.calls_while_locked.append("delete_dispatch")
            return None

    db = FakeDB(interview)
    client = GuardedClient()
    response = asyncio.run(start_interview_for_candidate(db, 99, 12, client, settings(), now=NOW))

    assert response.room_name == "interview-99"
    assert client.calls_while_locked == []
    assert db.locked is False


def test_schedule_falls_back_to_rule_based_when_groq_generation_fails(monkeypatch):
    from app.services import interview_service
    from app.services.question_planner import GroqQuestionGenerator, QuestionPlanningError

    job = Job(job_id=4, organization_id=8, title="Backend Engineer", description="Build APIs", requirements={"skills": ["Python"]})
    application = Application(application_id=10, job_id=4, candidate_id=22, resume_id=9, status="shortlisted")
    application.job = job
    application.interview = None
    interviewer = AIInterviewer(
        ai_interviewer_id=5,
        organization_id=8,
        is_active=True,
        model_provider="groq",
        model_name="test-model",
        configuration={"temperature": 0.1},
    )
    monkeypatch.setattr(
        interview_service,
        "get_settings",
        lambda: Settings(groq_api_key="test-key", groq_model="test-model"),
    )

    def fail(self, interview_config, count):
        raise QuestionPlanningError("provider unavailable")

    monkeypatch.setattr(GroqQuestionGenerator, "generate", fail)
    db = FakeDB(application, interviewer)

    result = schedule_interview(
        db,
        10,
        recruiter_user(),
        InterviewScheduleRequest(
            ai_interviewer_id=5,
            scheduled_at=NOW,
            duration_minutes=30,
            interview_type="technical",
            recruiter_questions=["Describe a production incident."],
            topics=["distributed systems"],
        ),
    )

    assert result.question_plan["questions"][0]["source"] == "recruiter"
    assert application.status == "interview_scheduled"

