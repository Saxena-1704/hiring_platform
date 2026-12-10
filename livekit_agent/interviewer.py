"""LiveKit-native interview agent and question tasks."""

from __future__ import annotations

import asyncio
import inspect
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from re import search
from typing import Any

from livekit.agents import Agent, AgentTask

from app.schemas.interview import QuestionPlan, QuestionPlanItem, TranscriptTurn

logger = logging.getLogger(__name__)


class InterviewRuntimeError(RuntimeError):
    """Raised when a LiveKit interview task cannot continue safely."""


@dataclass
class InterviewSessionData:
    """Passive per-session data owned by one InterviewAgent instance."""

    interview_id: int
    plan: QuestionPlan
    started_at: datetime
    max_follow_ups: int = 2
    max_duration_minutes: int = 60
    current_question_index: int = 0
    follow_up_count: int = 0
    completed: bool = False
    failed: bool = False
    closed: bool = False
    transcript: list[TranscriptTurn] = field(default_factory=list)
    seen_transcript_events: set[tuple[str, str]] = field(default_factory=set)


@dataclass(frozen=True)
class QuestionResult:
    question_id: str
    follow_up_count: int
    completed: bool
    reason: str | None = None


@dataclass(frozen=True)
class ConclusionResult:
    delivered: bool


class InterviewAgent(Agent):
    """Own the complete lifecycle and ordered progression of one interview."""

    def __init__(
        self,
        plan: QuestionPlan,
        interview_id: int,
        *,
        started_at: datetime | None = None,
        max_follow_ups: int = 2,
        max_duration_minutes: int = 60,
    ) -> None:
        plan = QuestionPlan.model_validate(plan)
        if max_follow_ups < 0 or max_follow_ups > 10:
            raise ValueError("max_follow_ups must be between 0 and 10")
        if max_duration_minutes < 1 or max_duration_minutes > 480:
            raise ValueError("max_duration_minutes must be between 1 and 480")
        initial_time = started_at or datetime.now(timezone.utc)
        if initial_time.tzinfo is None or initial_time.utcoffset() is None:
            raise ValueError("started_at must be timezone-aware")

        super().__init__(
            instructions=(
                "You are the interview agent. Use only speech and actions supplied by "
                "the active interview task. Do not invent or reorder planned questions."
            )
        )
        self.runtime = InterviewSessionData(
            interview_id=interview_id,
            plan=plan,
            started_at=initial_time,
            max_follow_ups=max_follow_ups,
            max_duration_minutes=max_duration_minutes,
        )
        self._active_task: InterviewQuestionTask | InterviewConclusionTask | None = None
        self._handlers_registered = False

    async def on_enter(self) -> None:
        """Run the ordered question stages and then conclude the interview."""
        self._register_session_handlers()
        try:
            while self.runtime.current_question_index < len(self.runtime.plan.questions):
                if self._deadline_expired():
                    logger.info("Interview time limit reached: interview_id=%s", self.runtime.interview_id)
                    await self._shutdown(drain=True)
                    return

                question = self.runtime.plan.questions[self.runtime.current_question_index]
                task = InterviewQuestionTask(self, question)
                self._active_task = task
                result = await task
                self._active_task = None

                if not result.completed:
                    self.runtime.failed = True
                    await self._shutdown(drain=False)
                    return
                if result.question_id != question.question_id:
                    raise InterviewRuntimeError("Question task returned a different question")
                self.runtime.current_question_index += 1
                self.runtime.follow_up_count = 0

            conclusion = InterviewConclusionTask(self)
            self._active_task = conclusion
            result = await conclusion
            self._active_task = None
            if not result.delivered:
                self.runtime.failed = True
                await self._shutdown(drain=False)
                return

            self.runtime.completed = True
            await self._shutdown(drain=True)
        except asyncio.CancelledError:
            self.runtime.failed = True
            raise
        except Exception:
            self.runtime.failed = True
            logger.exception("Interview agent failed: interview_id=%s", self.runtime.interview_id)
            await self._shutdown(drain=False)

    def _register_session_handlers(self) -> None:
        if self._handlers_registered:
            return
        self.session.on("user_state_changed")(self._on_user_state_changed)
        self.session.on("user_transcription_timeout")(self._on_transcription_timeout)
        self.session.on("error")(self._on_session_error)
        self.session.on("close")(self._on_session_close)
        self._handlers_registered = True

    def _on_user_state_changed(self, event: Any) -> None:
        logger.info(
            "Interview user state changed: interview_id=%s state=%s",
            self.runtime.interview_id,
            getattr(event, "new_state", ""),
        )
        task = self._active_task
        if isinstance(task, InterviewQuestionTask) and getattr(event, "new_state", "") == "away":
            task.notify_user_away()

    def _on_transcription_timeout(self, event: Any) -> None:
        logger.warning("LiveKit transcription timed out: interview_id=%s", self.runtime.interview_id)
        task = self._active_task
        if isinstance(task, InterviewQuestionTask):
            task.notify_transcription_timeout()

    def _on_session_error(self, event: Any) -> None:
        logger.error(
            "LiveKit session error: interview_id=%s error=%s",
            self.runtime.interview_id,
            getattr(event, "error", event),
        )
        task = self._active_task
        if task is not None:
            task.fail("LiveKit session error")

    def _on_session_close(self, event: Any) -> None:
        logger.info(
            "LiveKit session closed: interview_id=%s reason=%s",
            self.runtime.interview_id,
            getattr(event, "reason", ""),
        )
        self.runtime.closed = True
        task = self._active_task
        if task is not None:
            task.fail("LiveKit session closed")

    def record_agent_utterance(self, text: str, question_id: str) -> None:
        question = self._current_question(question_id)
        self._append_turn("agent", text, question.question_id)

    def record_candidate_utterance(self, text: str, question_id: str) -> None:
        question = self._current_question(question_id)
        self._append_turn("candidate", text, question.question_id)

    def claim_transcript_event(self, event: Any) -> bool:
        for attribute in ("item_id", "event_id", "segment_id", "utterance_id", "id"):
            value = getattr(event, attribute, None)
            if value is not None and not callable(value):
                key = ("identifier", str(value))
                break
        else:
            key = ("object", str(id(event)))
        if key in self.runtime.seen_transcript_events:
            return False
        self.runtime.seen_transcript_events.add(key)
        return True

    def _current_question(self, question_id: str) -> QuestionPlanItem:
        if self.runtime.completed or self.runtime.closed:
            raise InterviewRuntimeError("Interview is no longer active")
        question = self.runtime.plan.questions[self.runtime.current_question_index]
        if question.question_id != question_id:
            raise InterviewRuntimeError("Question does not match the active plan item")
        return question

    def _append_turn(self, speaker: str, text: str, question_id: str) -> None:
        timestamp = datetime.now(timezone.utc)
        if self.runtime.transcript and timestamp < self.runtime.transcript[-1].timestamp:
            raise InterviewRuntimeError("Transcript timestamps must be non-decreasing")
        self.runtime.transcript.append(
            TranscriptTurn(
                interview_id=self.runtime.interview_id,
                sequence=len(self.runtime.transcript) + 1,
                speaker=speaker,
                text=text,
                timestamp=timestamp,
                question_id=question_id,
            )
        )

    def _deadline_expired(self) -> bool:
        elapsed = (datetime.now(timezone.utc) - self.runtime.started_at).total_seconds() / 60
        return elapsed >= self.runtime.max_duration_minutes

    async def _shutdown(self, *, drain: bool) -> None:
        if self.runtime.closed and not self.runtime.completed:
            return
        try:
            result = self.session.shutdown(drain=drain)
            if inspect.isawaitable(result):
                await result
        except Exception:
            logger.exception("LiveKit shutdown failed: interview_id=%s", self.runtime.interview_id)


class InterviewQuestionTask(AgentTask[QuestionResult]):
    """Own one planned question, its answers, and its bounded follow-ups."""

    def __init__(self, agent: InterviewAgent, question: QuestionPlanItem) -> None:
        super().__init__(
            instructions=(
                "This task is one interview question. The question text supplied by the task "
                "is authoritative. Do not select another planned question."
            ),
            allow_interruptions=False,
        )
        self._agent = agent
        self.question = question
        self._answer_future: asyncio.Future[tuple[str, Any]] | None = None
        self._ready_for_candidate = False
        self._closed = False
        self._registered = False
        self._recovery_attempts = 0

    async def on_enter(self) -> None:
        self._register_transcript_handler()
        try:
            if not await self._speak(self.question.text):
                self._complete(QuestionResult(self.question.question_id, self._agent.runtime.follow_up_count, False, "question speech failed"))
                return
            if self._closed:
                self._complete(QuestionResult(self.question.question_id, self._agent.runtime.follow_up_count, False, "question task closed"))
                return
            self._agent.record_agent_utterance(self.question.text, self.question.question_id)
            self._ready_for_candidate = True

            while not self._closed:
                try:
                    answer, _event = await self._wait_for_answer()
                except InterviewRuntimeError as exc:
                    self._complete(QuestionResult(self.question.question_id, self._agent.runtime.follow_up_count, False, str(exc)))
                    return

                self._agent.record_candidate_utterance(answer, self.question.question_id)
                decision = self._decide_answer(answer)
                if decision is None:
                    self._complete(QuestionResult(self.question.question_id, self._agent.runtime.follow_up_count, True, "answer sufficient"))
                    return

                if self._agent.runtime.follow_up_count >= self._agent.runtime.max_follow_ups:
                    self._complete(QuestionResult(self.question.question_id, self._agent.runtime.follow_up_count, True, "follow-up limit reached"))
                    return

                self._agent.runtime.follow_up_count += 1
                if not await self._speak(decision):
                    self._complete(QuestionResult(self.question.question_id, self._agent.runtime.follow_up_count, False, "follow-up speech failed"))
                    return
                self._agent.record_agent_utterance(decision, self.question.question_id)
                self._ready_for_candidate = True
            self._complete(QuestionResult(self.question.question_id, self._agent.runtime.follow_up_count, False, "question task closed"))
        finally:
            self._closed = True
            self._unregister_transcript_handler()

    def notify_transcription_timeout(self) -> None:
        if self._ready_for_candidate and self._recovery_attempts < 1:
            self._recovery_attempts += 1
            asyncio.create_task(self._speak("I didn't catch that. Please continue when you're ready."))
            return
        self.fail("transcription timeout")

    def notify_user_away(self) -> None:
        if self._ready_for_candidate and self._recovery_attempts < 2:
            self._recovery_attempts += 1
            asyncio.create_task(self._speak("Are you still there? Please continue when you're ready."))
            return
        self.fail("candidate became inactive")

    def fail(self, reason: str) -> None:
        self._closed = True
        future = self._answer_future
        if future is not None and not future.done():
            future.set_exception(InterviewRuntimeError(reason))

    def _complete(self, result: QuestionResult) -> None:
        if not self.done():
            self.complete(result)

    def _register_transcript_handler(self) -> None:
        if self._registered:
            return
        self.session.on("user_input_transcribed")(self._on_user_input_transcribed)
        self._registered = True

    def _unregister_transcript_handler(self) -> None:
        if self._registered:
            self.session.off("user_input_transcribed", self._on_user_input_transcribed)
            self._registered = False

    def _on_user_input_transcribed(self, event: Any) -> None:
        asyncio.create_task(self._handle_transcript(event))

    async def _handle_transcript(self, event: Any) -> None:
        if not getattr(event, "is_final", False) or not self._ready_for_candidate or self._closed:
            return
        text = str(getattr(event, "transcript", "") or "").strip()
        if not text or not self._agent.claim_transcript_event(event):
            return
        future = self._answer_future
        if future is not None and not future.done():
            self._ready_for_candidate = False
            future.set_result((text, event))

    async def _wait_for_answer(self) -> tuple[str, Any]:
        self._answer_future = asyncio.get_running_loop().create_future()
        return await self._answer_future

    async def _speak(self, text: str) -> bool:
        try:
            handle = self.session.say(text, allow_interruptions=False)
            if inspect.isawaitable(handle):
                awaited = await handle
                if awaited is not None:
                    handle = awaited
            elif hasattr(handle, "wait_for_playout"):
                result = handle.wait_for_playout()
                if inspect.isawaitable(result):
                    await result
            if handle is None:
                return False
            if bool(getattr(handle, "interrupted", False)):
                return False
            done_method = getattr(handle, "done", None)
            if callable(done_method) and not done_method():
                return False
            exception_method = getattr(handle, "exception", None)
            return not callable(exception_method) or exception_method() is None
        except asyncio.CancelledError:
            return False
        except Exception:
            logger.exception("Interview speech failed: question_id=%s", self.question.question_id)
            return False

    def _decide_answer(self, answer: str) -> str | None:
        normalized = answer.casefold().strip()
        if not normalized or len(normalized.split()) < 2:
            return f"Could you clarify your answer to: {self.question.text}"
        if search(r"\b(i\s+don't\s+know|not\s+sure|unclear|no\s+idea)\b", normalized):
            return f"Could you clarify your answer to: {self.question.text}"
        words = answer.split()
        if len(words) < 6:
            return f"Could you expand on that, particularly regarding {self.question.expected_answer_topics[0]}?"
        if len(words) < 20 and not any(topic.casefold() in normalized for topic in self.question.expected_answer_topics):
            return f"Could you expand on that, particularly regarding {self.question.expected_answer_topics[0]}?"
        return None


class InterviewConclusionTask(AgentTask[ConclusionResult]):
    """Deliver the final response and report successful playout."""

    def __init__(self, agent: InterviewAgent) -> None:
        super().__init__(
            instructions="Conclude the interview briefly and thank the candidate.",
            allow_interruptions=False,
        )
        self._agent = agent

    async def on_enter(self) -> None:
        text = "Thank you for your time. That concludes the interview."
        delivered = await self._speak(text)
        self._complete(ConclusionResult(delivered=delivered))

    def fail(self, reason: str) -> None:
        self._complete(ConclusionResult(delivered=False))

    def _complete(self, result: ConclusionResult) -> None:
        if not self.done():
            self.complete(result)

    async def _speak(self, text: str) -> bool:
        try:
            handle = self.session.say(text, allow_interruptions=False)
            if inspect.isawaitable(handle):
                awaited = await handle
                if awaited is not None:
                    handle = awaited
            elif hasattr(handle, "wait_for_playout"):
                result = handle.wait_for_playout()
                if inspect.isawaitable(result):
                    await result
            if handle is None or bool(getattr(handle, "interrupted", False)):
                return False
            done_method = getattr(handle, "done", None)
            if callable(done_method) and not done_method():
                return False
            exception_method = getattr(handle, "exception", None)
            return not callable(exception_method) or exception_method() is None
        except asyncio.CancelledError:
            return False
        except Exception:
            logger.exception("Interview conclusion speech failed: interview_id=%s", self._agent.runtime.interview_id)
            return False


