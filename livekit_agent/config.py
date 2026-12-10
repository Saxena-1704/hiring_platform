"""Environment-backed configuration for the separate LiveKit service."""

from __future__ import annotations

import os
from dataclasses import dataclass


DEFAULT_STT_MODEL = "deepgram/flux-general-en"
DEFAULT_TTS_MODEL = "cartesia/sonic-3"
DEFAULT_TTS_VOICE = "9626c31c-bec5-4cca-baa8-f8ba9e84c8bc"


class LiveKitConfigurationError(ValueError):
    """Raised when required LiveKit service configuration is missing or invalid."""


@dataclass(frozen=True)
class LiveKitAgentSettings:
    """Settings owned by the LiveKit service, never exposed to the frontend."""

    url: str
    api_key: str
    api_secret: str
    language: str = "en"
    stt_model: str = DEFAULT_STT_MODEL
    tts_model: str = DEFAULT_TTS_MODEL
    tts_voice: str = DEFAULT_TTS_VOICE
    agent_name: str = "hiring-interviewer"

    @classmethod
    def from_env(cls) -> "LiveKitAgentSettings":
        """Load service credentials and model settings from environment variables."""
        required = {
            "LIVEKIT_URL": os.getenv("LIVEKIT_URL", "").strip(),
            "LIVEKIT_API_KEY": os.getenv("LIVEKIT_API_KEY", "").strip(),
            "LIVEKIT_API_SECRET": os.getenv("LIVEKIT_API_SECRET", "").strip(),
        }
        missing = [name for name, value in required.items() if not value]
        if missing:
            raise LiveKitConfigurationError(
                f"Missing required LiveKit environment variables: {', '.join(missing)}"
            )

        language = os.getenv("LIVEKIT_LANGUAGE", "en").strip().lower()
        if language != "en":
            raise LiveKitConfigurationError("The prototype supports English only (LIVEKIT_LANGUAGE=en)")

        return cls(
            url=required["LIVEKIT_URL"],
            api_key=required["LIVEKIT_API_KEY"],
            api_secret=required["LIVEKIT_API_SECRET"],
            language=language,
            stt_model=os.getenv("LIVEKIT_STT_MODEL", DEFAULT_STT_MODEL).strip(),
            tts_model=os.getenv("LIVEKIT_TTS_MODEL", DEFAULT_TTS_MODEL).strip(),
            tts_voice=os.getenv("LIVEKIT_TTS_VOICE", DEFAULT_TTS_VOICE).strip(),
            agent_name=os.getenv("LIVEKIT_AGENT_NAME", "hiring-interviewer").strip(),
        )
