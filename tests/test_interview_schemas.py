"""Focused validation tests for interview data contracts."""

from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from app.schemas.interview import InterviewConfig, JobContext, QuestionPlan, TranscriptTurn


def test_interview_config_accepts_planner_inputs() -> None:
    config = InterviewConfig(
        job_context={"title": "Backend Engineer", "requirements": {"skills": ["Python"]}},
        duration_minutes=45,
        interview_type="technical",
        recruiter_questions=["Describe a production incident."],
        topics=["Python", "distributed systems"],
        question_style="simple",
    )

    assert config.duration_minutes == 45
    assert config.topics == ["Python", "distributed systems"]
    assert config.question_style == "simple"


def test_interview_config_defaults_to_standard_question_style() -> None:
    config = InterviewConfig(
        job_context={"title": "Backend Engineer"},
        duration_minutes=30,
        interview_type="mixed",
    )

    assert config.question_style == "standard"


@pytest.mark.parametrize(
    "overrides",
    [
        {"duration_minutes": 0},
        {"interview_type": "invalid"},
        {"job_context": {}},
        {"topics": [" "]},
        {"question_style": "workflow"},
    ],
)
def test_interview_config_rejects_invalid_inputs(overrides: dict) -> None:
    values = {
        "job_context": {"title": "Engineer"},
        "duration_minutes": 30,
        "interview_type": "mixed",
    }
    values.update(overrides)

    with pytest.raises(ValidationError):
        InterviewConfig(**values)


def test_question_plan_requires_ordered_questions() -> None:
    plan = QuestionPlan(
        questions=[
            {
                "question_id": "q1",
                "sequence": 1,
                "text": "How do you test code?",
                "source": "recruiter",
                "competency": "quality",
                "expected_answer_topics": ["unit tests"],
            },
            {
                "question_id": "q2",
                "sequence": 2,
                "text": "Explain caching.",
                "source": "ai_generated",
                "competency": "system design",
                "expected_answer_topics": ["invalidation"],
                "evaluation_criteria": ["Explains cache invalidation trade-offs."],
            },
        ]
    )

    assert [question.sequence for question in plan.questions] == [1, 2]


def test_question_plan_rejects_invalid_source_and_sequence() -> None:
    with pytest.raises(ValidationError):
        QuestionPlan(
            questions=[
                {
                    "question_id": "q1",
                    "sequence": 2,
                    "text": "Question",
                    "source": "candidate",
                    "competency": "communication",
                    "expected_answer_topics": ["clarity"],
                }
            ]
        )


def test_transcript_turn_accepts_completed_utterance() -> None:
    turn = TranscriptTurn(
        interview_id=12,
        sequence=1,
        speaker="candidate",
        text="I would start by clarifying the requirements.",
        timestamp=datetime(2026, 1, 1, tzinfo=timezone.utc),
        question_id="q1",
    )

    assert turn.interview_id == 12
    assert turn.timestamp.tzinfo == timezone.utc


def test_transcript_turn_rejects_invalid_identity_and_blank_text() -> None:
    with pytest.raises(ValidationError):
        TranscriptTurn(
            interview_id=0,
            sequence=1,
            speaker="agent",
            text=" ",
            timestamp="not-a-timestamp",
        )


def test_job_context_validates_required_fields() -> None:
    context = JobContext(
        job_id=7,
        title="Backend Engineer",
        requirements={"skills": ["Python"]},
    )

    assert context.job_id == 7


@pytest.mark.parametrize(
    "payload",
    [
        {"title": " "},
        {"title": "Engineer", "job_id": 0},
    ],
)
def test_job_context_rejects_invalid_fields(payload: dict) -> None:
    with pytest.raises(ValidationError):
        JobContext(**payload)


@pytest.mark.parametrize(
    "payload",
    [
        {"text": " "},
        {"competency": " "},
        {"question_id": " "},
    ],
)
def test_question_plan_rejects_whitespace_required_strings(payload: dict) -> None:
    question = {
        "question_id": "q1",
        "sequence": 1,
        "text": "Explain the design.",
        "source": "recruiter",
        "competency": "system design",
        "expected_answer_topics": ["trade-offs"],
    }
    question.update(payload)

    with pytest.raises(ValidationError):
        QuestionPlan(questions=[question])


def test_transcript_turn_rejects_whitespace_text() -> None:
    with pytest.raises(ValidationError):
        TranscriptTurn(
            interview_id=1,
            sequence=1,
            speaker="agent",
            text=" ",
            timestamp=datetime(2026, 1, 1, tzinfo=timezone.utc),
        )
