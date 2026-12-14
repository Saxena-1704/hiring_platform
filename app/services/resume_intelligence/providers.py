"""LLM providers for structured resume extraction."""

from __future__ import annotations

from abc import ABC, abstractmethod
import time
import logging
from typing import Any

from groq import Groq

from app.config import get_settings
from app.schemas.resume import ParsedResume

logger = logging.getLogger(__name__)


class StructuredResumeProvider(ABC):
    """Provider-neutral interface for structured resume extraction."""

    @property
    @abstractmethod
    def parser_version(self) -> str:
        raise NotImplementedError

    @abstractmethod
    def parse_text(self, text: str) -> ParsedResume:
        raise NotImplementedError


class GroqResumeProvider(StructuredResumeProvider):
    """Extract a resume through Groq structured JSON output."""

    def __init__(self, client: Any | None = None, api_key: str | None = None, model: str | None = None) -> None:
        settings = get_settings()
        self.model = model or settings.groq_model
        key = api_key or settings.groq_api_key
        self.timeout_seconds = settings.groq_timeout_seconds
        self.max_retries = max(0, settings.groq_max_retries)
        if client is None:
            if not key:
                raise RuntimeError("GROQ_API_KEY must be configured to use Groq extraction")
            if not self.model:
                raise RuntimeError("GROQ_MODEL must be configured to use Groq extraction")
            client = Groq(api_key=key, timeout=self.timeout_seconds, max_retries=0)
        elif not self.model:
            raise RuntimeError("GROQ_MODEL must be configured to use Groq extraction")
        self.client = client

    @property
    def parser_version(self) -> str:
        return f"groq:{self.model}"

    def _is_transient(self, exc: Exception) -> bool:
        name = exc.__class__.__name__.lower()
        status = getattr(exc, "status_code", None) or getattr(getattr(exc, "response", None), "status_code", None)
        if isinstance(status, int) and status in {408, 409, 429, 500, 502, 503, 504}:
            return True
        return any(token in name for token in ("timeout", "ratelimit", "connection", "apiconnection", "serviceunavailable"))

    def parse_text(self, text: str) -> ParsedResume:
        schema = ParsedResume.model_json_schema()
        last_exc: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                logger.info(
                    "Groq resume parse request: model=%s attempt=%s text_chars=%s",
                    self.model,
                    attempt + 1,
                    len(text),
                )
                completion = self.client.chat.completions.create(
                    model=self.model,
                    temperature=0,
                    timeout=self.timeout_seconds,
                    response_format={"type": "json_object"},
                    messages=[
                        {
                            "role": "system",
                            "content": (
                                "Extract only information explicitly present in the resume. "
                                "Return one JSON object matching this Pydantic schema exactly. "
                                "Use null or empty arrays when information is unavailable. "
                                f"Schema: {schema}"
                            ),
                        },
                        {"role": "user", "content": text},
                    ],
                )
                content = completion.choices[0].message.content
                if not content:
                    raise ValueError("Groq returned an empty structured response")
                parsed = ParsedResume.model_validate_json(content)
                logger.info(
                    "Groq resume parse response accepted: model=%s attempt=%s response_chars=%s skills=%s projects=%s work_experience=%s",
                    self.model,
                    attempt + 1,
                    len(content),
                    len(parsed.skills),
                    len(parsed.projects),
                    len(parsed.work_experience),
                )
                return parsed
            except Exception as exc:
                last_exc = exc
                logger.warning(
                    "Groq resume parse failed: model=%s attempt=%s error_type=%s transient=%s",
                    self.model,
                    attempt + 1,
                    type(exc).__name__,
                    self._is_transient(exc),
                )
                if attempt >= self.max_retries or not self._is_transient(exc):
                    raise
                time.sleep(min(0.5 * (2**attempt), 2.0))
        raise ValueError("Groq resume parsing failed") from last_exc
