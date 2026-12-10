"""Tests for the provider-independent question planner."""

import pytest

from app.schemas.interview import InterviewConfig, QuestionPlanItem
from app.services.question_planner import QuestionGenerator, QuestionPlanner, QuestionPlanningError


def config(**overrides) -> InterviewConfig:
    values = {
        "job_context": {
            "job_id": 4,
            "title": "Backend Engineer",
            "requirements": {"skills": ["Python", "PostgreSQL"]},
        },
        "duration_minutes": 32,
        "interview_type": "technical",
        "recruiter_questions": [],
        "topics": ["system design"],
    }
    values.update(overrides)
    return InterviewConfig(**values)


class DeterministicGenerator(QuestionGenerator):
    def __init__(self, questions: list[QuestionPlanItem] | None = None) -> None:
        self.questions = questions or []
        self.calls: list[int] = []

    def generate(self, interview_config: InterviewConfig, count: int) -> list[QuestionPlanItem]:
        self.calls.append(count)
        return self.questions[:count]


def generated_question(
    question_id: str = "generated-1",
    text: str = "Describe a scalable design.",
) -> QuestionPlanItem:
    return QuestionPlanItem(
        question_id=question_id,
        sequence=99,
        text=text,
        source="ai_generated",
        competency="system design",
        expected_answer_topics=["trade-offs"],
        evaluation_criteria=["Explains relevant trade-offs."],
    )


def test_planner_preserves_all_recruiter_questions_and_adds_generated_questions() -> None:
    generator = DeterministicGenerator([generated_question("generated-1")])
    interview_plan = QuestionPlanner(generator).plan(
        config(
            duration_minutes=24,
            recruiter_questions=["How do you use Python?", "Describe a production incident."],
        )
    )

    assert [question.source for question in interview_plan.questions] == [
        "recruiter", "recruiter", "ai_generated"
    ]
    assert interview_plan.questions[0].text == "How do you use Python?"
    assert [question.sequence for question in interview_plan.questions] == [1, 2, 3]
    assert generator.calls == [1]


def test_planner_does_not_generate_beyond_duration_target() -> None:
    generator = DeterministicGenerator(
        [generated_question(f"generated-{index}", f"Describe scalable design option {index}.") for index in range(4)]
    )
    interview_plan = QuestionPlanner(generator).plan(config(duration_minutes=16))

    assert len(interview_plan.questions) == 2
    assert generator.calls == [2]


def test_planner_always_keeps_recruiter_questions_even_when_they_exceed_target() -> None:
    generator = DeterministicGenerator()
    interview_plan = QuestionPlanner(generator).plan(
        config(duration_minutes=8, recruiter_questions=["Q1", "Q2", "Q3"])
    )

    assert [question.text for question in interview_plan.questions] == ["Q1", "Q2", "Q3"]
    assert generator.calls == [0]


def test_default_generator_uses_topics_and_job_requirements() -> None:
    interview_plan = QuestionPlanner().plan(config(duration_minutes=24))

    assert len(interview_plan.questions) == 3
    assert all(question.source == "ai_generated" for question in interview_plan.questions)
    assert {question.competency for question in interview_plan.questions} >= {"system design", "Python"}


def test_default_generator_handles_empty_recruiter_questions_requirements_and_topics() -> None:
    interview_plan = QuestionPlanner().plan(
        config(
            recruiter_questions=[],
            topics=[],
            job_context={"title": "Backend Engineer", "requirements": {}},
            duration_minutes=1,
        )
    )

    assert len(interview_plan.questions) == 1
    assert "technical skills for Backend Engineer" in interview_plan.questions[0].text


def test_short_interview_requests_one_generated_question() -> None:
    generator = DeterministicGenerator([generated_question()])

    interview_plan = QuestionPlanner(generator).plan(config(duration_minutes=1))

    assert len(interview_plan.questions) == 1
    assert generator.calls == [1]


def test_planner_rejects_fewer_provider_questions_than_requested() -> None:
    generator = DeterministicGenerator([generated_question()])

    with pytest.raises(QuestionPlanningError, match="unexpected number"):
        QuestionPlanner(generator).plan(config(duration_minutes=16))


def test_planner_rejects_duplicate_provider_ids() -> None:
    generator = DeterministicGenerator(
        [generated_question("duplicate"), generated_question("duplicate")]
    )

    with pytest.raises(QuestionPlanningError, match="Duplicate question ID"):
        QuestionPlanner(generator).plan(config(duration_minutes=16))


def test_planner_rejects_duplicate_provider_text() -> None:
    generator = DeterministicGenerator(
        [generated_question("generated-1"), generated_question("generated-2")]
    )

    with pytest.raises(QuestionPlanningError, match="Duplicate question text"):
        QuestionPlanner(generator).plan(config(duration_minutes=16))


def test_planner_rejects_generated_question_overlapping_recruiter_question() -> None:
    duplicate = generated_question()
    duplicate.text = "How do you use Python?"
    generator = DeterministicGenerator([duplicate])

    with pytest.raises(QuestionPlanningError, match="Duplicate question text"):
        QuestionPlanner(generator).plan(
            config(duration_minutes=16, recruiter_questions=["  HOW DO YOU USE PYTHON?  "])
        )


def test_planner_rejects_duplicate_recruiter_questions() -> None:
    with pytest.raises(QuestionPlanningError, match="Duplicate recruiter"):
        QuestionPlanner().plan(
            config(
                duration_minutes=16,
                recruiter_questions=["Describe testing.", " describe TESTING. "],
            )
        )


def test_planner_rejects_malformed_provider_output() -> None:
    class MalformedGenerator(QuestionGenerator):
        def generate(self, interview_config: InterviewConfig, count: int):
            return [{"source": "invalid"}]

    with pytest.raises(QuestionPlanningError):
        QuestionPlanner(MalformedGenerator()).plan(config(duration_minutes=8))


def test_planner_converts_provider_failures_to_planning_error() -> None:
    class FailingGenerator(QuestionGenerator):
        def generate(self, interview_config: InterviewConfig, count: int):
            raise RuntimeError("provider unavailable")

    with pytest.raises(QuestionPlanningError):
        QuestionPlanner(FailingGenerator()).plan(config(duration_minutes=8))
