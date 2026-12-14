"""Tests for the provider-independent question planner."""

import json
from types import SimpleNamespace

import pytest

from app.schemas.interview import InterviewConfig, QuestionPlanItem
from app.services.question_planner import (
    GroqQuestionGenerator,
    QuestionGenerator,
    QuestionPlanner,
    QuestionPlanningError,
)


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


def test_planner_adds_resume_questions_even_when_recruiter_fills_target() -> None:
    generator = DeterministicGenerator([
        generated_question("generated-1", "How did you build the workflow in your project?"),
        generated_question("generated-2", "What is JWT and how does it work?"),
    ])
    interview_plan = QuestionPlanner(generator).plan(
        config(
            duration_minutes=8,
            recruiter_questions=["Q1"],
            candidate_context={"skills": ["LangChain", "Python"], "projects": ["RAG workflow"]},
        )
    )

    assert [question.source for question in interview_plan.questions] == ["recruiter", "ai_generated"]
    assert generator.calls == [1]
    assert interview_plan.questions[1].text.startswith("How did you build")


def test_rule_based_generator_uses_resume_project_details() -> None:
    interview_plan = QuestionPlanner().plan(
        config(
            duration_minutes=16,
            recruiter_questions=[],
            candidate_context={
                "skills": ["LangChain", "FastAPI"],
                "project_details": ["RAG workflow | stack: LangChain, Pinecone | Built doc QA pipeline"],
            },
        )
    )
    texts = [q.text for q in interview_plan.questions]
    assert any("How did you build" in t and "RAG workflow" in t for t in texts)
    assert any("JWT" in t or "LangChain" in t or "context" in t.lower() for t in texts)


def test_simple_rule_based_generator_asks_easy_technology_questions() -> None:
    interview_plan = QuestionPlanner().plan(
        config(
            duration_minutes=60,
            recruiter_questions=[],
            question_style="simple",
            candidate_context={
                "skills": ["Python", "FastAPI"],
                "project_details": ["RAG workflow | stack: LangChain, Qdrant | Built doc QA pipeline"],
            },
        )
    )
    texts = [question.text for question in interview_plan.questions]

    assert len(texts) == 7
    assert len(set(texts)) == 7
    assert any("FastAPI" in text for text in texts)
    assert any("LangChain" in text for text in texts)
    assert any("Qdrant" in text for text in texts)
    assert all(text.startswith(("What is ", "What are ", "What does ", "What do ")) for text in texts)
    assert all(text.count("?") == 1 for text in texts)
    assert all(len(text.split()) <= 22 for text in texts)
    banned = ("workflow", "architecture", "pipeline", "implementation", "trade-off", "project")
    assert not any(phrase in text.casefold() for text in texts for phrase in banned)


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


class FakeGroqClient:
    def __init__(self, content: str | None) -> None:
        self.calls: list[dict] = []
        completions = SimpleNamespace(create=self._create)
        self._content = content
        self.chat = SimpleNamespace(completions=completions)

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        message = SimpleNamespace(content=self._content)
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])


def test_groq_generator_validates_and_normalizes_questions() -> None:
    content = json.dumps(
        {
            "questions": [
                {
                    "text": "Tell me about a difficult migration you led.",
                    "competency": "delivery",
                    "expected_answer_topics": ["migration", "trade-offs"],
                }
            ]
        }
    )
    client = FakeGroqClient(content)
    generator = GroqQuestionGenerator(client=client, model="test-model", temperature=0.2)

    questions = generator.generate(
        config(
            candidate_context={
                "professional_summary": "Backend engineer with 6 years of experience.",
                "skills": ["Python", "PostgreSQL"],
                "recent_roles": ["Senior Engineer at Acme"],
                "projects": ["Led a zero-downtime migration"],
            }
        ),
        1,
    )

    assert len(questions) == 1
    assert questions[0].source == "ai_generated"
    assert questions[0].question_id == "ai-1"
    assert questions[0].sequence == 1
    assert questions[0].expected_answer_topics == ["migration", "trade-offs"]
    call = client.calls[0]
    assert call["response_format"] == {"type": "json_object"}
    assert call["temperature"] == 0.2
    assert "zero-downtime migration" in call["messages"][1]["content"]


def test_groq_generator_rejects_invalid_json() -> None:
    generator = GroqQuestionGenerator(client=FakeGroqClient("not-json"), model="test-model")

    with pytest.raises(QuestionPlanningError, match="invalid question JSON"):
        generator.generate(config(), 1)


def test_groq_simple_generator_prompts_for_easy_technology_questions() -> None:
    content = json.dumps(
        {
            "questions": [
                {
                    "text": "What is FastAPI?",
                    "competency": "FastAPI",
                    "expected_answer_topics": ["FastAPI", "definition"],
                }
            ]
        }
    )
    client = FakeGroqClient(content)
    generator = GroqQuestionGenerator(client=client, model="test-model")

    questions = generator.generate(
        config(
            question_style="simple",
            candidate_context={
                "skills": ["Python", "FastAPI"],
                "project_details": ["RAG workflow | stack: LangChain, Qdrant | Built doc QA pipeline"],
            },
        ),
        1,
    )

    assert questions[0].text == "What is FastAPI?"
    system_prompt = client.calls[0]["messages"][0]["content"]
    user_prompt = client.calls[0]["messages"][1]["content"]
    assert "short definition or usage question" in system_prompt
    assert "Do not ask about projects" in system_prompt
    assert "Resume technologies:" in user_prompt
    assert "FastAPI" in user_prompt
    assert "Qdrant" in user_prompt


def test_groq_simple_generator_rejects_workflow_questions() -> None:
    content = json.dumps(
        {
            "questions": [
                {
                    "text": "How did you build the whole multi-agent workflow end-to-end?",
                    "competency": "workflow",
                    "expected_answer_topics": ["workflow"],
                }
            ]
        }
    )
    generator = GroqQuestionGenerator(client=FakeGroqClient(content), model="test-model")

    with pytest.raises(QuestionPlanningError, match="Simple questions"):
        generator.generate(config(question_style="simple"), 1)
