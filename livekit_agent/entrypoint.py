"""Standalone LiveKit AgentServer entrypoint for the hiring prototype."""

from __future__ import annotations

import json
import logging
from typing import Any

from app.schemas.interview import QuestionPlan
from livekit_agent.config import LiveKitAgentSettings
from livekit_agent.interviewer import InterviewAgent

logger = logging.getLogger(__name__)


def agent_from_room_metadata(
    metadata: str | bytes,
    *,
    max_follow_ups: int = 2,
    max_duration_minutes: int = 60,
) -> InterviewAgent:
    """Build an interview agent from prototype room metadata.

    The metadata contract is intentionally transport-only and contains no
    credentials. The backend remains responsible for producing the finalized
    question plan; this function only constructs the existing coordinator.
    """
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
    return InterviewAgent(
        plan,
        interview_id,
        max_follow_ups=max_follow_ups,
        max_duration_minutes=max_duration_minutes,
    )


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

    @server.rtc_session(agent_name=settings.agent_name)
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
        agent = agent_from_room_metadata(ctx.job.metadata)
        logger.info(
            "LiveKit job metadata parsed: job_id=%s interview_id=%s",
            getattr(ctx.job, "id", ""),
            agent.runtime.interview_id,
        )
        session = AgentSession(
            stt=inference.STT(model=settings.stt_model, language=settings.language),
            tts=inference.TTS(
                model=settings.tts_model,
                voice=settings.tts_voice,
                language=settings.language,
            ),
            userdata=agent.runtime,
            user_away_timeout=15.0,
            transcription_timeout=10.0,
        )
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
