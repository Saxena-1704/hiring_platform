"""Question planning independent of interview execution and persistence."""

import json
import logging
from abc import ABC, abstractmethod
from collections.abc import Iterable
from typing import Any

from groq import Groq
from pydantic import ValidationError

from app.config import get_settings
from app.schemas.interview import InterviewConfig, QuestionPlan, QuestionPlanItem

logger = logging.getLogger(__name__)


class QuestionPlanningError(RuntimeError):
    """Raised when a question provider cannot produce a valid plan fragment."""


_SIMPLE_QUESTION_BANNED_PHRASES = (
    "workflow",
    "architecture",
    "pipeline",
    "implementation",
    "implemented",
    "trade-off",
    "tradeoff",
    "metrics",
    "end-to-end",
    "walk me through",
    "walk us through",
    "how did you build",
    "how do you build",
    "orchestrat",
    "multi-agent",
    "project",
    "experience",
    "how ",
    "why ",
    "difference",
    "explain",
    "describe",
)
_SIMPLE_QUESTION_MULTIPART_MARKERS = (
    " and how ",
    " and why ",
    " and what ",
    " and describe ",
    " and explain ",
    " including ",
    " as well as ",
)
_SIMPLE_FALLBACK_TECHNOLOGIES = (
    "an API",
    "a database",
    "Git",
    "JSON",
    "HTTP",
    "an embedding",
    "a vector database",
    "JWT",
    "prompt engineering",
    "an LLM",
)


class QuestionGenerator(ABC):
    """Provider-neutral interface for generating additional questions."""

    @abstractmethod
    def generate(self, config: InterviewConfig, count: int) -> list[QuestionPlanItem]:
        """Return exactly the requested number of validated or raw questions."""
        raise NotImplementedError


class RuleBasedQuestionGenerator(QuestionGenerator):
    """Deterministic generator used when no LLM is configured."""

    def generate(self, config: InterviewConfig, count: int) -> list[QuestionPlanItem]:
        if count <= 0:
            return []

        templates = _rule_based_templates(config)
        generated: list[QuestionPlanItem] = []
        for index in range(count):
            template = templates[index % len(templates)]
            generated.append(
                QuestionPlanItem(
                    question_id=f"ai-{index + 1}",
                    sequence=index + 1,
                    text=template["text"],
                    source="ai_generated",
                    competency=template["competency"],
                    expected_answer_topics=template["expected_answer_topics"],
                    evaluation_criteria=template["evaluation_criteria"],
                )
            )
        return generated


class GroqQuestionGenerator(QuestionGenerator):
    """Generate resume-tailored questions through Groq structured JSON output."""

    def __init__(
        self,
        client: Any | None = None,
        api_key: str | None = None,
        model: str | None = None,
        temperature: float = 0.4,
    ) -> None:
        settings = get_settings()
        self.model = model or settings.groq_model
        key = api_key or settings.groq_api_key
        if client is None:
            if not key:
                raise RuntimeError("GROQ_API_KEY must be configured to generate questions")
            if not self.model:
                raise RuntimeError("GROQ_MODEL must be configured to generate questions")
            client = Groq(api_key=key, timeout=20.0, max_retries=1)
        elif not self.model:
            raise RuntimeError("GROQ_MODEL must be configured to generate questions")
        self.client = client
        self.temperature = temperature

    def generate(self, config: InterviewConfig, count: int) -> list[QuestionPlanItem]:
        if count <= 0:
            return []

        logger.info(
            "Groq question request: model=%s style=%s count=%s candidate_context=%s skills=%s project_details=%s",
            self.model,
            config.question_style,
            count,
            config.candidate_context is not None,
            len(config.candidate_context.skills) if config.candidate_context is not None else 0,
            len(config.candidate_context.project_details) if config.candidate_context is not None else 0,
        )

        schema = {
            "questions": [
                {
                    "question_id": "ai-1",
                    "sequence": 1,
                    "text": "A resume-tailored interview question.",
                    "source": "ai_generated",
                    "competency": "competency name",
                    "expected_answer_topics": ["topic"],
                    "evaluation_criteria": ["criterion"],
                }
            ]
        }
        if config.question_style == "simple":
            system_prompt = (
                "You write very easy practice interview questions for a specific candidate. "
                "Use only technologies named in the resume context below; never invent experience, employers, or skills. "
                f"Return exactly {count} question(s) as one JSON object matching this shape: {schema}. "
                "Set source to 'ai_generated'. Do not duplicate recruiter questions. "
                "Each question must be a short definition or usage question about exactly one technology, "
                "starting with 'What is', 'What are', 'What does', or 'What do'. "
                "Good examples: 'What is FastAPI?' and 'What is JWT used for?'. "
                "Keep every question between 3 and 18 words with exactly one question mark. "
                "Do not ask about projects, experience, workflows, architecture, design, implementation, pipelines, "
                "trade-offs, metrics, or how the candidate built something. "
                "Do not combine multiple technologies or multiple questions. "
                "Use each technology only once. Keep expected_answer_topics to 1-3 short items."
            )
        else:
            system_prompt = (
                "You write interview questions for a specific candidate. "
                "Use only facts supplied below; never invent experience, employers, or skills. "
                f"Return exactly {count} question(s) as one JSON object matching this shape: {schema}. "
                "Set source to 'ai_generated'. Do not duplicate recruiter questions. "
                "Ask concrete questions that probe how the candidate built/implemented things and how technologies work. "
                "When resume context is available, include at least one question grounded in a named project/role from the resume "
                "and at least one technical fundamentals/how-it-works or why-this-choice question relevant to the job/skills. "
                "Include expected_answer_topics that name the key concepts/technologies to listen for."
            )
        messages = [
            {
                "role": "system",
                "content": system_prompt,
            },
            {
                "role": "user",
                "content": _question_generation_prompt(config, count),
            },
        ]
        completion = self.client.chat.completions.create(
            model=self.model,
            temperature=self.temperature,
            response_format={"type": "json_object"},
            messages=messages,
        )
        content = completion.choices[0].message.content
        if not content:
            raise QuestionPlanningError("Groq returned an empty question response")
        logger.info("Groq question response received: model=%s response_chars=%s", self.model, len(content))
        try:
            payload = json.loads(content)
        except json.JSONDecodeError as exc:
            raise QuestionPlanningError("Groq returned invalid question JSON") from exc
        raw_questions = payload.get("questions") if isinstance(payload, dict) else None
        if not isinstance(raw_questions, list):
            raise QuestionPlanningError("Groq response must contain a questions list")

        questions: list[QuestionPlanItem] = []
        for index, raw in enumerate(raw_questions, start=1):
            if not isinstance(raw, dict):
                raise QuestionPlanningError("Groq returned a malformed question")
            values = dict(raw)
            values["source"] = "ai_generated"
            values.setdefault("question_id", f"ai-{index}")
            values.setdefault("sequence", index)
            values.setdefault("evaluation_criteria", [])
            try:
                question = QuestionPlanItem.model_validate(values)
            except ValidationError as exc:
                raise QuestionPlanningError("Groq returned an invalid question") from exc
            if config.question_style == "simple":
                _validate_simple_question(question.text)
            questions.append(question)
        logger.info("Groq question response accepted: model=%s question_count=%s", self.model, len(questions))
        return questions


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
        if generated_count == 0 and _has_candidate_context(config):
            generated_count = min(2, max(1, target_count))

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


def _question_generation_prompt(config: InterviewConfig, count: int) -> str:
    job = config.job_context
    requirements = job.requirements if isinstance(job.requirements, dict) else {}
    lines = [
        f"Generate {count} interview question(s).",
        f"Interview type: {config.interview_type}.",
        f"Duration: {config.duration_minutes} minutes.",
        f"Job title: {job.title}.",
    ]
    if config.question_style == "simple":
        lines.append("Question style: easy definition or usage questions only.")
        lines.append(
            "Ask only 'What is X?' or 'What is X used for?' questions about technologies "
            "listed in the resume. Do not ask about projects, workflows, architecture, "
            "implementation, trade-offs, or multiple technologies."
        )
    if job.description:
        lines.append(f"Job description: {job.description}")
    if requirements:
        lines.append(f"Job requirements: {json.dumps(requirements, sort_keys=True)}")
    if config.topics:
        lines.append(f"Focus topics: {', '.join(config.topics)}.")
    if config.recruiter_questions:
        lines.append("Do not duplicate these recruiter questions: " + " | ".join(config.recruiter_questions))
    lines.append("Candidate context (only use what is provided):")
    if config.question_style == "simple":
        lines.append(_simple_candidate_context_prompt(config))
    else:
        lines.append(_candidate_context_prompt(config))
    return "\n".join(lines)


def _simple_candidate_context_prompt(config: InterviewConfig) -> str:
    candidate = config.candidate_context
    if candidate is None:
        return "No candidate context is available. Use basic technologies such as an API or a database."
    parts: list[str] = []
    if candidate.professional_summary:
        parts.append(f"Summary: {candidate.professional_summary}")
    technologies = _resume_technologies(config)
    if technologies:
        parts.append("Resume technologies: " + ", ".join(technologies[:15]))
    elif candidate.projects:
        parts.append(f"Projects: {'; '.join(candidate.projects[:3])}")
    if not parts:
        return "No technologies were detected. Use basic technologies such as an API or a database."
    return "\n".join(parts)


def _resume_technologies(config: InterviewConfig) -> list[str]:
    candidate = config.candidate_context
    if candidate is None:
        return []
    technologies: list[str] = list(candidate.skills)
    for detail in candidate.project_details:
        for part in detail.split("|"):
            label, separator, value = part.partition(":")
            if separator and label.strip().casefold() == "stack":
                technologies.extend(item.strip() for item in value.split(","))
    return _unique(item for item in technologies if item and item.strip())


def _candidate_context_prompt(config: InterviewConfig) -> str:
    candidate = config.candidate_context
    if candidate is None:
        return "No candidate context is available."
    parts: list[str] = []
    if candidate.professional_summary:
        parts.append(f"Summary: {candidate.professional_summary}")
    if candidate.skills:
        parts.append(f"Skills: {', '.join(candidate.skills)}")
    if candidate.recent_roles:
        parts.append(f"Recent roles: {'; '.join(candidate.recent_roles)}")
    if candidate.experience_highlights:
        parts.append("Experience highlights: " + " | ".join(candidate.experience_highlights))
    if candidate.project_details:
        parts.append("Project details: " + " | ".join(candidate.project_details))
    elif candidate.projects:
        parts.append(f"Projects: {'; '.join(candidate.projects)}")
    return "\n".join(parts) or "No candidate context is available."


def _has_candidate_context(config: InterviewConfig) -> bool:
    candidate = config.candidate_context
    if candidate is None:
        return False
    return any((candidate.professional_summary, candidate.skills, candidate.recent_roles, candidate.projects, candidate.project_details, candidate.experience_highlights))


def _planning_topics(config: InterviewConfig) -> list[str]:
    """Extract stable, human-readable topics without inventing job facts."""
    topics = [topic.strip() for topic in config.topics if topic.strip()]
    requirements = config.job_context.requirements
    if isinstance(requirements, dict):
        topics.extend(_string_values(requirements))
    candidate = config.candidate_context
    if candidate is not None:
        topics.extend(candidate.skills[:10])
    if not topics:
        topics.append(f"{config.interview_type} skills for {config.job_context.title.strip()}")
    return _unique(topics)


def _rule_based_templates(config: InterviewConfig) -> list[dict[str, Any]]:
    if config.question_style == "simple":
        return _simple_rule_based_templates(config)

    templates: list[dict[str, Any]] = []
    candidate = config.candidate_context
    if candidate is not None:
        for detail in candidate.project_details[:2]:
            name = detail.split("|", 1)[0].strip() or "this project"
            templates.append({
                "text": f"I saw {name} on your resume. How did you build it end-to-end, and what were the key technical decisions you made?",
                "competency": name,
                "expected_answer_topics": [name, "architecture", "trade-offs", "implementation"],
                "evaluation_criteria": ["Explains architecture and implementation choices with concrete trade-offs."],
            })
        for detail in candidate.experience_highlights[:1]:
            role = detail.split(":", 1)[0].strip() or "your recent role"
            templates.append({
                "text": f"In {role}, what was a challenging technical problem you solved, and how did you solve it?",
                "competency": role,
                "expected_answer_topics": ["problem solving", "implementation", "impact"],
                "evaluation_criteria": ["Describes a concrete problem, approach, and outcome."],
            })
        for skill in candidate.skills[:3]:
            templates.append(_technical_how_question(skill))

    for topic in _planning_topics(config)[:4]:
        templates.append(_technical_how_question(topic))

    # Fixed technical fundamentals the user asked for; kept general/relevant.
    templates.extend([
        {
            "text": "What is JWT, and how does it work in an authentication flow?",
            "competency": "authentication",
            "expected_answer_topics": ["JWT", "header", "payload", "signature", "authentication"],
            "evaluation_criteria": ["Explains JWT structure and how verification/signing works."],
        },
        {
            "text": "What is context in an application or LLM workflow, and how do you manage it effectively?",
            "competency": "context management",
            "expected_answer_topics": ["context", "state", "memory", "tokens"],
            "evaluation_criteria": ["Explains what context is and practical ways to manage it."],
        },
        {
            "text": "What prompting techniques do you use to get reliable results from an LLM?",
            "competency": "prompting",
            "expected_answer_topics": ["prompting", "few-shot", "constraints", "evaluation"],
            "evaluation_criteria": ["Names concrete prompting techniques and when to use them."],
        },
    ])

    if not templates:
        title = config.job_context.title.strip() or "this role"
        templates.append({
            "text": f"How would you apply your technical skills to succeed as a {title}?",
            "competency": title,
            "expected_answer_topics": [title, "problem solving"],
            "evaluation_criteria": ["Gives a concrete, role-relevant answer."],
        })
    return _unique_templates(templates)


def _simple_rule_based_templates(config: InterviewConfig) -> list[dict[str, Any]]:
    templates: list[dict[str, Any]] = []
    technologies = _resume_technologies(config)
    logger.info(
        "Simple rule-based templates: resume_technology_count=%s default_technology_count=%s",
        len(technologies),
        len(_SIMPLE_FALLBACK_TECHNOLOGIES),
    )
    for topic in technologies:
        templates.append(_simple_technology_template(topic, "definition"))
        templates.append(_simple_technology_template(topic, "usage"))
    for topic in _SIMPLE_FALLBACK_TECHNOLOGIES:
        templates.append(_simple_technology_template(topic, "definition"))
        templates.append(_simple_technology_template(topic, "usage"))
    return _unique_templates(templates)


def _simple_technology_template(topic: str, kind: str) -> dict[str, Any]:
    clean = topic.strip()
    if kind == "usage":
        text = f"What is {clean} used for?"
        topic_name = "usage"
    else:
        text = f"What is {clean}?"
        topic_name = "definition"
    return {
        "text": text,
        "competency": clean,
        "expected_answer_topics": [clean, topic_name],
        "evaluation_criteria": [f"Explains the {topic_name} of {clean} simply and accurately."],
    }


def _validate_simple_question(text: str) -> None:
    clean = " ".join(text.split())
    lowered = f" {clean.casefold()} "
    if not 3 <= len(clean.split()) <= 22:
        raise QuestionPlanningError("Simple questions must be between 3 and 22 words")
    if clean.count("?") != 1:
        raise QuestionPlanningError("Simple questions must contain exactly one question mark")
    if not clean.casefold().startswith(("what is ", "what are ", "what does ", "what do ")):
        raise QuestionPlanningError("Simple questions must ask what a technology is or what it is used for")
    if any(phrase in lowered for phrase in _SIMPLE_QUESTION_BANNED_PHRASES):
        raise QuestionPlanningError("Simple questions must not ask about workflows, projects, or implementation")
    if any(marker in lowered for marker in _SIMPLE_QUESTION_MULTIPART_MARKERS):
        raise QuestionPlanningError("Simple questions must ask about one thing at a time")


def _technical_how_question(topic: str) -> dict[str, Any]:
    clean = topic.strip()
    lowered = clean.casefold()
    if "langchain" in lowered:
        text = "How does LangChain work in a typical LLM application, and when would you choose it over a simpler direct API approach?"
    elif "jwt" in lowered:
        text = "What is JWT, and how does it work in an authentication flow?"
    elif "context" in lowered:
        text = "What is context in an application or LLM workflow, and how do you manage it effectively?"
    elif "prompt" in lowered:
        text = "What prompting techniques do you use to get reliable results from an LLM?"
    else:
        text = f"How does {clean} work, and when would you choose it for a real project?"
    return {
        "text": text,
        "competency": clean,
        "expected_answer_topics": [clean, "how it works", "trade-offs"],
        "evaluation_criteria": [f"Explains how {clean} works and when to use it."],
    }


def _unique_templates(templates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for template in templates:
        key = str(template.get("text", "")).strip().casefold()
        if not key or key in seen:
            continue
        seen.add(key)
        result.append(template)
    return result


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
