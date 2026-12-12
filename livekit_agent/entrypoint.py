"""Standalone LiveKit AgentServer entrypoint for the hiring prototype."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any

from app.schemas.interview import QuestionPlan
from livekit_agent.config import LiveKitAgentSettings
from livekit_agent.interviewer import (
    InterviewAgent,
    InterviewSessionData,
    evaluate_interview,
)

try:
    from livekit.plugins import groq as _groq
except ImportError:  # pragma: no cover - optional at runtime
    _groq = None

logger = logging.getLogger(__name__)


def _parse_metadata(metadata: str | bytes) -> tuple[dict[str, Any], int, QuestionPlan]:
    if isinstance(metadata, bytes):
        metadata = metadata.decode("utf-8")
    try:
        payload: Any = json.loads(metadata)
        interview_id = int(payload["interview_id"])
        plan = QuestionPlan.model_validate(payload["question_plan"])
    except (KeyError, TypeError, ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(
            "Room metadata must contain interview_id and a finalized question_plan"
        ) from exc
    if not isinstance(payload, dict):
        raise ValueError("Room metadata must be a JSON object")
    return payload, interview_id, plan


def _coerce_int(value: Any, *, default: int, minimum: int, maximum: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, parsed))


def agent_from_room_metadata(
    metadata: str | bytes,
    *,
    max_follow_ups: int | None = None,
    max_duration_minutes: int | None = None,
    followup_decider: Any | None = None,
) -> InterviewAgent:
    """Build an interview agent from prototype room metadata.

    The metadata contract is intentionally transport-only and contains no
    credentials. The backend remains responsible for producing the finalized
    question plan; this function only constructs the existing coordinator.
    """
    payload, interview_id, plan = _parse_metadata(metadata)
    follow_ups = max_follow_ups
    if follow_ups is None:
        follow_ups = _coerce_int(payload.get("max_follow_ups"), default=2, minimum=0, maximum=10)
    duration = max_duration_minutes
    if duration is None:
        duration = _coerce_int(payload.get("duration_minutes"), default=60, minimum=1, maximum=480)
    return InterviewAgent(
        plan,
        interview_id,
        max_follow_ups=follow_ups,
        max_duration_minutes=duration,
        persona=payload.get("persona") if isinstance(payload.get("persona"), str) else None,
        system_prompt=payload.get("system_prompt") if isinstance(payload.get("system_prompt"), str) else None,
        candidate_summary=(
            payload.get("candidate_summary") if isinstance(payload.get("candidate_summary"), str) else None
        ),
        followup_decider=followup_decider,
    )


def _build_llm(settings: LiveKitAgentSettings) -> Any | None:
    if not settings.groq_api_key or not settings.groq_model:
        logger.info("Groq LLM is not configured; using deterministic speech only")
        return None
    if _groq is None:
        logger.warning("livekit-plugins-groq is not installed; using deterministic speech only")
        return None
    return _groq.LLM(
        model=settings.groq_model,
        api_key=settings.groq_api_key,
        temperature=settings.llm_temperature,
    )


def _build_followup_decider(settings: LiveKitAgentSettings) -> Any | None:
    if not settings.groq_api_key or not settings.groq_model:
        return None
    try:
        from livekit_agent.followups import GroqFollowUpDecider

        return GroqFollowUpDecider(
            api_key=settings.groq_api_key,
            model=settings.groq_model,
            temperature=min(settings.llm_temperature, 0.4),
        )
    except Exception:
        logger.warning("Follow-up decider unavailable; using deterministic follow-ups", exc_info=True)
        return None


async def _post_session_report(ctx: Any, settings: LiveKitAgentSettings) -> None:
    if not settings.backend_api_url or not settings.internal_api_secret:
        logger.info("Session report skipped: backend reporting is not configured")
        return
    try:
        session = ctx.primary_session
        runtime = session.userdata
    except Exception:
        logger.exception("Session report skipped: primary session is unavailable")
        return
    if not isinstance(runtime, InterviewSessionData):
        logger.warning("Session report skipped: session userdata is not InterviewSessionData")
        return

    session_report: dict[str, Any] | None
    try:
        session_report = ctx.make_session_report(session).to_dict()
    except Exception:
        logger.warning("LiveKit session report could not be generated", exc_info=True)
        session_report = None

    evaluation = evaluate_interview(runtime)
    failed_reason = (runtime.failed_reason or "").strip()[:2000] or None
    body = {
        "transcript": [turn.model_dump(mode="json") for turn in runtime.transcript],
        "session_report": session_report,
        "failed": runtime.failed,
        "failed_reason": failed_reason,
        "completed": runtime.completed,
        "ended_at": datetime.now(timezone.utc).isoformat(),
        "evaluation": evaluation.model_dump(mode="json") if evaluation else None,
    }
    url = (
        f"{settings.backend_api_url.rstrip('/')}/interviews/"
        f"{runtime.interview_id}/session-report"
    )
    try:
        import httpx

        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.post(
                url,
                content=json.dumps(body, default=str),
                headers={
                    "Content-Type": "application/json",
                    "X-Internal-Token": settings.internal_api_secret,
                },
            )
        if response.status_code >= 400:
            logger.error(
                "Session report rejected: interview_id=%s status=%s body=%s",
                runtime.interview_id,
                response.status_code,
                response.text[:500],
            )
        else:
            logger.info(
                "Session report accepted: interview_id=%s status=%s",
                runtime.interview_id,
                response.status_code,
            )
    except Exception:
        logger.exception("Session report POST failed: interview_id=%s", runtime.interview_id)


def build_server() -> Any:
    """Create the LiveKit server lazily so unit tests need no LiveKit install."""
    try:
        from livekit.agents import AgentServer
    except ImportError as exc:  # pragma: no cover - exercised by local setup, not unit tests
        raise RuntimeError(
            "Install requirements-livekit.txt before starting the LiveKit service"
        ) from exc

    settings = LiveKitAgentSettings.from_env()
    server = AgentServer()

    async def on_session_end(ctx: Any) -> None:
        await _post_session_report(ctx, settings)

    @server.rtc_session(agent_name=settings.agent_name, on_session_end=on_session_end)
    async def entrypoint(ctx: Any) -> None:
        from livekit.agents import AgentSession, inference, room_io

        logger.info(
            "LiveKit job entrypoint started: job_id=%s dispatch_id=%s room=%s agent_name=%s",
            getattr(ctx.job, "id", ""),
            getattr(ctx.job, "dispatch_id", ""),
            getattr(ctx.job.room, "name", ""),
            settings.agent_name,
        )

        @ctx.room.on("participant_connected")
        def on_participant_connected(participant: Any) -> None:
            logger.info(
                "Room participant connected: room=%s identity=%s kind=%s",
                getattr(ctx.job.room, "name", ""),
                getattr(participant, "identity", ""),
                getattr(participant, "kind", ""),
            )

        @ctx.room.on("participant_disconnected")
        def on_participant_disconnected(participant: Any) -> None:
            logger.info(
                "Room participant disconnected: room=%s identity=%s kind=%s",
                getattr(ctx.job.room, "name", ""),
                getattr(participant, "identity", ""),
                getattr(participant, "kind", ""),
            )

        participant = await ctx.wait_for_participant()
        logger.info(
            "Candidate participant available: room=%s identity=%s kind=%s",
            getattr(ctx.job.room, "name", ""),
            getattr(participant, "identity", ""),
            getattr(participant, "kind", ""),
        )
        payload, _, _ = _parse_metadata(ctx.job.metadata)
        agent = agent_from_room_metadata(ctx.job.metadata, followup_decider=_build_followup_decider(settings))
        logger.info(
            "LiveKit job metadata parsed: job_id=%s interview_id=%s",
            getattr(ctx.job, "id", ""),
            agent.runtime.interview_id,
        )
        voice = payload.get("voice")
        if not isinstance(voice, str) or not voice.strip():
            voice = settings.tts_voice
        session_kwargs: dict[str, Any] = {
            "stt": inference.STT(model=settings.stt_model, language=settings.language),
            "tts": inference.TTS(
                model=settings.tts_model,
                voice=voice,
                language=settings.language,
            ),
            "userdata": agent.runtime,
            "user_away_timeout": 15.0,
            "transcription_timeout": 10.0,
            "turn_handling": {"preemptive_generation": {"enabled": False}},
        }
        llm = _build_llm(settings)
        if llm is not None:
            session_kwargs["llm"] = llm
        session = AgentSession(**session_kwargs)
        logger.info(
            "Starting AgentSession: job_id=%s room=%s close_on_disconnect=false",
            getattr(ctx.job, "id", ""),
            getattr(ctx.job.room, "name", ""),
        )
        await session.start(
            room=ctx.room,
            room_options=room_io.RoomOptions(close_on_disconnect=False),
            agent=agent,
        )
        logger.info("AgentSession started: job_id=%s", getattr(ctx.job, "id", ""))

    return server


def main() -> None:  # pragma: no cover - exercised by the service runner
    from livekit.agents import cli

    cli.run_app(build_server())


if __name__ == "__main__":
    main()
