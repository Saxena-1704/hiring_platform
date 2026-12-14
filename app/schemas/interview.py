"""Validation contracts for interview planning and completed transcripts."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator


InterviewType = Literal["technical", "behavioral", "mixed", "custom"]
QuestionSource = Literal["recruiter", "ai_generated"]
QuestionStyle = Literal["standard", "simple"]
Speaker = Literal["agent", "candidate"]
InterviewActionType = Literal["ask", "follow_up", "clarify", "next_question", "end"]
Recommendation = Literal["strongly_recommend", "recommend", "neutral", "not_recommend"]


def _validate_non_blank_string(value: str) -> str:
    """Reject strings that contain no non-whitespace characters."""
    if not value.strip():
        raise ValueError("value must not be blank")
    return value


def _validate_optional_non_blank_string(value: str | None) -> str | None:
    if value is not None:
        return _validate_non_blank_string(value)
    return value


def _validate_non_blank(values: list[str]) -> list[str]:
    """Reject blank entries while preserving the caller's values."""
    if any(not value.strip() for value in values):
        raise ValueError("items must not be blank")
    return values


class CandidateContext(BaseModel):
    """Provider-neutral candidate details used to tailor generated questions.

    This is a compact projection of the parsed resume so planners can ask
    resume-aware questions without depending on the resume ORM model.
    """

    professional_summary: str | None = None
    skills: list[str] = Field(default_factory=list, max_length=200)
    recent_roles: list[str] = Field(default_factory=list, max_length=50)
    projects: list[str] = Field(default_factory=list, max_length=50)
    project_details: list[str] = Field(default_factory=list, max_length=50)
    experience_highlights: list[str] = Field(default_factory=list, max_length=50)

    _validate_lists = field_validator(
        "skills", "recent_roles", "projects", "project_details", "experience_highlights"
    )(_validate_non_blank)
    _validate_summary = field_validator("professional_summary")(_validate_optional_non_blank_string)


class InterviewConfig(BaseModel):
    """Inputs used to create an interview question plan.

    ``job_context`` intentionally remains structured and provider-neutral so a
    future planner can receive job fields without coupling this contract to an
    ORM model.
    """

    job_context: "JobContext"
    duration_minutes: int = Field(ge=1, le=240)
    interview_type: InterviewType
    recruiter_questions: list[str] = Field(default_factory=list, max_length=100)
    topics: list[str] = Field(default_factory=list, max_length=100)
    candidate_context: CandidateContext | None = None
    question_style: QuestionStyle = "standard"

    _validate_recruiter_questions = field_validator("recruiter_questions")(_validate_non_blank)
    _validate_topics = field_validator("topics")(_validate_non_blank)


class QuestionPlanItem(BaseModel):
    """One ordered question in a finalized interview plan."""

    question_id: str = Field(min_length=1, max_length=100)
    sequence: int = Field(ge=1)
    text: str = Field(min_length=1, max_length=5_000)
    source: QuestionSource
    competency: str = Field(min_length=1, max_length=200)
    expected_answer_topics: list[str] = Field(min_length=1, max_length=100)
    evaluation_criteria: list[str] = Field(default_factory=list, max_length=100)

    _validate_question_id = field_validator("question_id")(_validate_non_blank_string)
    _validate_text = field_validator("text")(_validate_non_blank_string)
    _validate_competency = field_validator("competency")(_validate_non_blank_string)
    _validate_expected_topics = field_validator("expected_answer_topics")(_validate_non_blank)
    _validate_evaluation_criteria = field_validator("evaluation_criteria")(_validate_non_blank)


class QuestionPlan(BaseModel):
    """The ordered questions an interviewer should ask."""

    questions: list[QuestionPlanItem] = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def validate_order(self) -> "QuestionPlan":
        sequences = [question.sequence for question in self.questions]
        if sequences != list(range(1, len(sequences) + 1)):
            raise ValueError("question sequences must be unique and start at 1")
        return self


class InterviewScheduleRequest(BaseModel):
    """Recruiter-owned inputs used to finalize one interview plan."""

    ai_interviewer_id: int = Field(ge=1)
    scheduled_at: datetime
    duration_minutes: int = Field(ge=1, le=240)
    interview_type: InterviewType
    recruiter_questions: list[str] = Field(default_factory=list, max_length=100)
    topics: list[str] = Field(default_factory=list, max_length=100)

    _validate_recruiter_questions = field_validator("recruiter_questions")(_validate_non_blank)
    _validate_topics = field_validator("topics")(_validate_non_blank)

    @field_validator("scheduled_at")
    @classmethod
    def require_scheduled_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("scheduled_at must be timezone-aware")
        return value


class InterviewResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    interview_id: int
    application_id: int
    ai_interviewer_id: int
    scheduled_at: datetime | None
    started_at: datetime | None
    ended_at: datetime | None
    status: str
    duration_minutes: int | None
    question_plan: QuestionPlan | None


class CandidateInterviewSummary(BaseModel):
    """Safe interview summary embedded in candidate application responses."""

    model_config = ConfigDict(from_attributes=True)

    interview_id: int
    scheduled_at: datetime | None
    duration_minutes: int | None
    status: str


class CandidateInterviewResponse(CandidateInterviewSummary):
    """Candidate-visible interview details without internal interview data."""

    application_id: int
    started_at: datetime | None
    ended_at: datetime | None


class RecruiterInterviewResponse(InterviewResponse):
    """Recruiter-visible interview details for an authorized organization."""

    job_id: int
    organization_id: int
    candidate_id: int | None
    candidate_name: str | None = None
    candidate_email: EmailStr | None = None


class AIInterviewerOptionResponse(BaseModel):
    """Safe organization-scoped AI interviewer option for scheduling."""

    model_config = ConfigDict(from_attributes=True)

    ai_interviewer_id: int
    name: str
    voice: str | None = None
    is_active: bool | None = None


class LiveKitStartResponse(BaseModel):
    livekit_url: str
    room_name: str
    participant_token: str


class PublicInterviewStartResponse(LiveKitStartResponse):
    """Credentials for a no-account, resume-driven practice interview."""

    interview_id: int = Field(ge=1)
    question_count: int = Field(ge=1)


class LiveKitWebhookResponse(BaseModel):
    accepted: bool


class TranscriptTurn(BaseModel):
    """One completed utterance in an interview transcript."""

    interview_id: int = Field(ge=1)
    sequence: int = Field(ge=1)
    speaker: Speaker
    text: str = Field(min_length=1, max_length=50_000)
    timestamp: datetime
    question_id: str | None = Field(default=None, min_length=1, max_length=100)

    @field_validator("timestamp")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("timestamp must be timezone-aware")
        return value

    _validate_text = field_validator("text")(_validate_non_blank_string)
    _validate_question_id = field_validator("question_id")(_validate_non_blank_string)


class InterviewEvaluationPayload(BaseModel):
    """Structured post-interview evaluation produced by the LiveKit agent."""

    score: float | None = Field(default=None, ge=0, le=100)
    strengths: list[str] = Field(default_factory=list)
    weaknesses: list[str] = Field(default_factory=list)
    recommendation: Recommendation | None = None
    feedback: str | None = None


class SessionReportRequest(BaseModel):
    """Session artifact posted by the LiveKit agent when the interview ends."""

    transcript: list[TranscriptTurn] = Field(default_factory=list)
    session_report: dict[str, Any] | None = None
    failed: bool = False
    failed_reason: str | None = Field(default=None, min_length=1, max_length=2_000)
    completed: bool = False
    ended_at: datetime | None = None
    evaluation: InterviewEvaluationPayload | None = None

    @field_validator("ended_at")
    @classmethod
    def require_timezone(cls, value: datetime | None) -> datetime | None:
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("ended_at must be timezone-aware")
        return value


class JobContext(BaseModel):
    """Provider-neutral job information supplied to the question planner."""

    job_id: int | None = Field(default=None, ge=1)
    title: str = Field(min_length=1, max_length=200)
    description: str | None = None
    requirements: dict[str, Any] | None = None

    _validate_title = field_validator("title")(_validate_non_blank_string)


class InterviewerLimits(BaseModel):
    """Safety limits for deterministic adaptive-interviewer decisions."""

    max_follow_ups: int = Field(default=2, ge=0, le=10)
    max_duration_minutes: int = Field(default=60, ge=1, le=480)


class InterviewState(BaseModel):
    """Mutable state supplied by the caller between interviewer decisions.

    After ``ask`` or ``next_question``, persist the returned agent turn and
    set ``awaiting_answer=True``. After a candidate answer is persisted, set
    it to ``False`` before deciding again. After ``follow_up`` or ``clarify``,
    persist the returned agent turn, increment ``follow_up_count``, and keep
    the same question index. After ``next_question``, advance the index and
    reset ``follow_up_count`` to zero. Mark ``completed=True`` after ``end``.
    """

    interview_id: int = Field(ge=1)
    started_at: datetime
    current_question_index: int = Field(default=0, ge=0)
    follow_up_count: int = Field(default=0, ge=0)
    awaiting_answer: bool = False
    completed: bool = False

    @field_validator("started_at")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("started_at must be timezone-aware")
        return value


class InterviewAction(BaseModel):
    """Validated next action returned by the adaptive interviewer."""

    action: InterviewActionType
    question_id: str | None = Field(default=None, min_length=1, max_length=100)
    question_sequence: int | None = Field(default=None, ge=1)
    text: str | None = Field(default=None, min_length=1, max_length=5_000)
    follow_up_count: int = Field(default=0, ge=0, le=10)
    reason: str | None = Field(default=None, min_length=1, max_length=200)

    _validate_question_id = field_validator("question_id")(_validate_optional_non_blank_string)
    _validate_text = field_validator("text")(_validate_optional_non_blank_string)
    _validate_reason = field_validator("reason")(_validate_optional_non_blank_string)

    @model_validator(mode="after")
    def validate_action_payload(self) -> "InterviewAction":
        if self.action == "end":
            if self.question_id is not None or self.question_sequence is not None or self.text is not None:
                raise ValueError("end actions must not contain a question payload")
            return self
        if self.question_id is None or self.question_sequence is None or self.text is None:
            raise ValueError("question actions require question_id, sequence, and text")
        return self
