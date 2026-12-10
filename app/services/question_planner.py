"""Question planning independent of interview execution and persistence."""

from abc import ABC, abstractmethod
from collections.abc import Iterable
from typing import Any

from pydantic import ValidationError

from app.schemas.interview import InterviewConfig, QuestionPlan, QuestionPlanItem


class QuestionPlanningError(RuntimeError):
    """Raised when a question provider cannot produce a valid plan fragment."""


class QuestionGenerator(ABC):
    """Provider-neutral interface for generating additional questions."""

    @abstractmethod
    def generate(self, config: InterviewConfig, count: int) -> list[QuestionPlanItem]:
        """Return exactly the requested number of validated or raw questions."""
        raise NotImplementedError


class RuleBasedQuestionGenerator(QuestionGenerator):
    """Deterministic initial generator used when no LLM is configured."""

    def generate(self, config: InterviewConfig, count: int) -> list[QuestionPlanItem]:
        if count <= 0:
            return []

        topics = _planning_topics(config)
        generated: list[QuestionPlanItem] = []
        for index in range(count):
            topic = topics[index % len(topics)]
            generated.append(
                QuestionPlanItem(
                    question_id=f"ai-{index + 1}",
                    sequence=index + 1,
                    text=f"How would you apply {topic} in this role?",
                    source="ai_generated",
                    competency=topic,
                    expected_answer_topics=[topic],
                    evaluation_criteria=[f"Explains practical use of {topic} and relevant trade-offs."],
                )
            )
        return generated


class QuestionPlanner:
    """Combine recruiter questions with validated generated questions."""

    # Prototype estimate only: one question per eight minutes is not a
    # guarantee of interview pacing and does not account for answer length,
    # introductions, follow-ups, or closing time.
    minutes_per_question = 8

    def __init__(self, generator: QuestionGenerator | None = None) -> None:
        self.generator = generator or RuleBasedQuestionGenerator()

    def plan(self, config: InterviewConfig) -> QuestionPlan:
        self._reject_duplicate_recruiter_questions(config.recruiter_questions)
        recruiter_questions = [
            self._recruiter_question(config, index, text)
            for index, text in enumerate(config.recruiter_questions, start=1)
        ]

        target_count = max(1, config.duration_minutes // self.minutes_per_question)
        generated_count = max(0, target_count - len(recruiter_questions))

        try:
            generated_questions = self.generator.generate(config, generated_count)
            generated_questions = [QuestionPlanItem.model_validate(question) for question in generated_questions]
        except (ValidationError, TypeError, ValueError, QuestionPlanningError) as exc:
            raise QuestionPlanningError("Question generator returned invalid output") from exc
        except Exception as exc:
            raise QuestionPlanningError("Question generator failed") from exc

        if len(generated_questions) != generated_count:
            raise QuestionPlanningError("Question generator returned an unexpected number of questions")

        questions = recruiter_questions + generated_questions
        if not questions:
            raise QuestionPlanningError("Question planner produced no questions")

        self._reject_duplicate_questions(questions)

        # Provider sequence values are intentionally ignored: the planner owns
        # the final order and assigns one contiguous sequence.
        normalized = [question.model_copy(update={"sequence": index}) for index, question in enumerate(questions, start=1)]
        try:
            return QuestionPlan(questions=normalized)
        except ValidationError as exc:
            raise QuestionPlanningError("Question planner produced an invalid plan") from exc

    @staticmethod
    def _reject_duplicate_recruiter_questions(questions: list[str]) -> None:
        seen: set[str] = set()
        for question in questions:
            key = question.strip().casefold()
            if key in seen:
                raise QuestionPlanningError("Duplicate recruiter question text")
            seen.add(key)

    @staticmethod
    def _reject_duplicate_questions(questions: list[QuestionPlanItem]) -> None:
        seen_ids: set[str] = set()
        seen_text: set[str] = set()
        for question in questions:
            if question.question_id in seen_ids:
                raise QuestionPlanningError("Duplicate question ID")
            text_key = question.text.strip().casefold()
            if text_key in seen_text:
                raise QuestionPlanningError("Duplicate question text")
            seen_ids.add(question.question_id)
            seen_text.add(text_key)

    @staticmethod
    def _recruiter_question(config: InterviewConfig, index: int, text: str) -> QuestionPlanItem:
        clean_text = text.strip()
        competency = _matching_topic(clean_text, config)
        if competency is None:
            competency = "recruiter-defined"
        return QuestionPlanItem(
            question_id=f"recruiter-{index}",
            sequence=index,
            text=clean_text,
            source="recruiter",
            competency=competency,
            expected_answer_topics=[competency],
            evaluation_criteria=["Addresses the intent of the recruiter-provided question."],
        )


def _planning_topics(config: InterviewConfig) -> list[str]:
    """Extract stable, human-readable topics without inventing job facts."""
    topics = [topic.strip() for topic in config.topics if topic.strip()]
    requirements = config.job_context.requirements
    if isinstance(requirements, dict):
        topics.extend(_string_values(requirements))
    if not topics:
        topics.append(f"{config.interview_type} skills for {config.job_context.title.strip()}")
    return _unique(topics)


def _string_values(value: Any) -> Iterable[str]:
    if isinstance(value, str) and value.strip():
        yield value.strip()
    elif isinstance(value, dict):
        for nested in value.values():
            yield from _string_values(nested)
    elif isinstance(value, (list, tuple, set)):
        for nested in value:
            yield from _string_values(nested)


def _matching_topic(text: str, config: InterviewConfig) -> str | None:
    lowered = text.casefold()
    for topic in _planning_topics(config):
        if topic.casefold() in lowered:
            return topic
    return None


def _unique(values: Iterable[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        key = value.casefold()
        if key not in seen:
            seen.add(key)
            result.append(value)
    return result
