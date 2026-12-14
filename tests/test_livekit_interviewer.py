"""Tests for the LiveKit-native deterministic interviewer."""

import json
from datetime import datetime, timezone

import pytest

from app.schemas.interview import QuestionPlan, QuestionPlanItem
from livekit.agents import Agent, AgentTask

pytest.importorskip(
    "livekit_agent.entrypoint",
    reason="The LiveKit agent now lives in the standalone interviewer_livekit_agent repository",
)
from livekit_agent.entrypoint import agent_from_room_metadata
from livekit_agent.interviewer import (
    InterviewAgent,
    InterviewConclusionTask,
    InterviewQuestionTask,
    evaluate_interview,
)


STARTED_AT = datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc)


def plan() -> QuestionPlan:
    return QuestionPlan(
        questions=[
            QuestionPlanItem(
                question_id="q1",
                sequence=1,
                text="Describe your Python experience.",
                source="recruiter",
                competency="Python",
                expected_answer_topics=["Python"],
            ),
            QuestionPlanItem(
                question_id="q2",
                sequence=2,
                text="How would you design a resilient service?",
                source="ai_generated",
                competency="resilience",
                expected_answer_topics=["resilience"],
            ),
        ]
    )


def agent() -> InterviewAgent:
    return InterviewAgent(plan(), 7, started_at=STARTED_AT)


def test_livekit_subclass_architecture_is_authoritative() -> None:
    assert issubclass(InterviewAgent, Agent)
    assert issubclass(InterviewQuestionTask, AgentTask)
    assert issubclass(InterviewConclusionTask, AgentTask)


def test_room_metadata_constructs_livekit_agent_with_finalized_plan() -> None:
    payload = {"interview_id": 7, "question_plan": plan().model_dump(mode="json")}

    interview_agent = agent_from_room_metadata(json.dumps(payload))

    assert isinstance(interview_agent, InterviewAgent)
    assert interview_agent.runtime.interview_id == 7
    assert interview_agent.runtime.plan == plan()
    assert interview_agent.runtime.current_question_index == 0


def test_agent_owns_ordered_transcript_and_rejects_future_question() -> None:
    interview_agent = agent()
    interview_agent.record_agent_utterance(plan().questions[0].text, "q1")
    interview_agent.record_candidate_utterance("I use Python in production services.", "q1")

    assert [turn.speaker for turn in interview_agent.runtime.transcript] == ["agent", "candidate"]
    assert [turn.sequence for turn in interview_agent.runtime.transcript] == [1, 2]

    try:
        interview_agent.record_agent_utterance(plan().questions[1].text, "q2")
    except Exception as exc:
        assert "active plan item" in str(exc)
    else:
        raise AssertionError("future planned question was accepted")


def test_duplicate_transcript_event_ids_are_rejected() -> None:
    interview_agent = agent()
    first = type("Event", (), {"item_id": "item-1"})()
    duplicate = type("Event", (), {"item_id": "item-1"})()

    assert interview_agent.claim_transcript_event(first) is True
    assert interview_agent.claim_transcript_event(duplicate) is False


import asyncio

def test_question_task_preserves_deterministic_follow_up_rules() -> None:
    interview_agent = agent()
    task = InterviewQuestionTask.__new__(InterviewQuestionTask)
    task._agent = interview_agent
    task.question = plan().questions[0]

    assert asyncio.run(task._decide_answer("I don't know")) == (
        "Could you clarify your answer to: Describe your Python experience."
    )
    assert asyncio.run(task._decide_answer("I worked on several services with a team.")) == (
        "Could you expand on that, particularly regarding Python?"
    )
    assert asyncio.run(task._decide_answer(
        "I have used Python extensively to build production services."
    )) is None


def test_question_task_uses_llm_follow_up_when_available() -> None:
    interview_agent = agent()
    class Decider:
        def decide(self, **_kwargs):
            return type('R', (), {'follow_up': 'Why did you choose LangChain for that workflow?'})()
    interview_agent.followup_decider = Decider()
    task = InterviewQuestionTask.__new__(InterviewQuestionTask)
    task._agent = interview_agent
    task.question = plan().questions[0]
    answer = "I used Python and LangChain to build a workflow that ingested docs and answered questions for users."
    assert asyncio.run(task._decide_answer(answer)) == "Why did you choose LangChain for that workflow?"



def test_question_task_cannot_choose_a_future_question() -> None:
    interview_agent = agent()
    task = InterviewQuestionTask.__new__(InterviewQuestionTask)
    task._agent = interview_agent
    task.question = plan().questions[0]

    assert task.question.question_id == "q1"
    assert interview_agent.runtime.current_question_index == 0


def test_conclusion_is_a_typed_livekit_task() -> None:
    assert issubclass(InterviewConclusionTask, AgentTask)
    assert "on_enter" in InterviewConclusionTask.__dict__


def test_room_metadata_carries_persona_duration_and_follow_up_limit() -> None:
    payload = {
        "interview_id": 7,
        "question_plan": plan().model_dump(mode="json"),
        "duration_minutes": 25,
        "max_follow_ups": 3,
        "persona": "Avery",
        "candidate_summary": "Backend engineer with Python experience.",
    }

    interview_agent = agent_from_room_metadata(json.dumps(payload))

    assert interview_agent.runtime.max_duration_minutes == 25
    assert interview_agent.runtime.max_follow_ups == 3


def test_evaluate_interview_returns_structured_evaluation() -> None:
    interview_agent = agent()
    interview_agent.record_agent_utterance(plan().questions[0].text, "q1")
    interview_agent.record_candidate_utterance(
        "I have used Python extensively to build and operate production services.",
        "q1",
    )

    evaluation = evaluate_interview(interview_agent.runtime)

    assert evaluation is not None
    assert evaluation.score is not None
    assert evaluation.recommendation in {
        "strongly_recommend",
        "recommend",
        "neutral",
        "not_recommend",
    }
    assert evaluation.feedback
