"""Tests for finalizing LiveKit interview sessions and internal reporting."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi import HTTPException

from app.config import Settings
from app.models.application import Application
from app.models.interview import Interview
from app.models.interview_transcript import InterviewTranscript
from app.schemas.interview import (
    InterviewEvaluationPayload,
    SessionReportRequest,
    TranscriptTurn,
)
from app.services.interview_service import finalize_interview_session


NOW = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)


class ReportDB:
    def __init__(self, *objects):
        self.queue = list(objects)
        self.added = []
        self.commits = 0

    def scalar(self, _statement):
        return self.queue.pop(0) if self.queue else None

    def add(self, value):
        self.added.append(value)

    def commit(self):
        self.commits += 1

    def refresh(self, _value):
        pass


def interview(status: str = "in_progress") -> Interview:
    application = Application(application_id=10, candidate_id=12, status="interview_scheduled")
    record = Interview(
        interview_id=99,
        application_id=10,
        ai_interviewer_id=5,
        scheduled_at=NOW,
        started_at=NOW,
        duration_minutes=30,
        status=status,
    )
    record.application = application
    return record


def payload(**overrides) -> SessionReportRequest:
    values = {
        "transcript": [
            {
                "interview_id": 99,
                "sequence": 1,
                "speaker": "agent",
                "text": "Describe a production incident.",
                "timestamp": NOW,
                "question_id": "q1",
            },
            {
                "interview_id": 99,
                "sequence": 2,
                "speaker": "candidate",
                "text": "I diagnosed a database outage and restored service.",
                "timestamp": NOW + timedelta(minutes=1),
                "question_id": "q1",
            },
        ],
        "session_report": {"duration_ms": 90_000},
        "ended_at": NOW + timedelta(minutes=30),
        "completed": True,
        "evaluation": InterviewEvaluationPayload(
            score=72.5,
            strengths=["Clear diagnosis"],
            weaknesses=["Could add metrics"],
            recommendation="recommend",
            feedback="Solid troubleshooting narrative.",
        ),
    }
    values.update(overrides)
    return SessionReportRequest(**values)


def test_completed_session_persists_transcript_and_evaluation() -> None:
    record = interview()
    db = ReportDB(record, None, None)

    result = finalize_interview_session(db, 99, payload())

    assert result.status == "completed"
    assert result.application.status == "interview_completed"
    assert result.ended_at == NOW + timedelta(minutes=30)
    transcript = next(value for value in db.added if isinstance(value, InterviewTranscript))
    assert transcript.duration_seconds == 90
    assert [turn["speaker"] for turn in transcript.transcript] == ["agent", "candidate"]
    assert transcript.failed is False
    evaluation = next(value for value in db.added if value.__class__.__name__ == "Evaluation")
    assert evaluation.score == Decimal("72.5")
    assert evaluation.recommendation == "recommend"
    assert db.commits == 1


def test_failed_session_marks_interview_failed_without_completing_application() -> None:
    record = interview()
    db = ReportDB(record, None, None)

    result = finalize_interview_session(
        db,
        99,
        payload(failed=True, failed_reason="agent crashed", completed=False, evaluation=None),
    )

    assert result.status == "failed"
    assert result.application.status == "interview_scheduled"
    transcript = next(value for value in db.added if isinstance(value, InterviewTranscript))
    assert transcript.failed is True
    assert transcript.failed_reason == "agent crashed"


def test_session_report_route_requires_matching_internal_token(monkeypatch) -> None:
    from app.routers.interviews import session_report

    monkeypatch.setattr(
        "app.routers.interviews.get_settings",
        lambda: Settings(internal_api_secret="expected-secret"),
    )
    with pytest.raises(HTTPException) as error:
        session_report(99, payload(), "wrong-secret", ReportDB())
    assert error.value.status_code == 401

    record = interview()
    db = ReportDB(record, None, None)
    response = session_report(99, payload(), "expected-secret", db)
    assert response == {"interview_id": 99, "status": "completed"}


def test_session_report_route_is_disabled_without_secret(monkeypatch) -> None:
    from app.routers.interviews import session_report

    monkeypatch.setattr(
        "app.routers.interviews.get_settings",
        lambda: Settings(internal_api_secret=None),
    )
    with pytest.raises(HTTPException) as error:
        session_report(99, payload(), "anything", ReportDB())
    assert error.value.status_code == 503
