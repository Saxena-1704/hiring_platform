"""LLM providers for structured resume extraction."""

from abc import ABC, abstractmethod
from typing import Any

from groq import Groq

from app.config import get_settings
from app.schemas.resume import ParsedResume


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
        if client is None:
            if not key:
                raise RuntimeError("GROQ_API_KEY must be configured to use Groq extraction")
            if not self.model:
                raise RuntimeError("GROQ_MODEL must be configured to use Groq extraction")
            client = Groq(api_key=key)
        elif not self.model:
            raise RuntimeError("GROQ_MODEL must be configured to use Groq extraction")
        self.client = client

    @property
    def parser_version(self) -> str:
        return f"groq:{self.model}"

    def parse_text(self, text: str) -> ParsedResume:
        schema = ParsedResume.model_json_schema()
        completion = self.client.chat.completions.create(
            model=self.model,
            temperature=0,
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
        return ParsedResume.model_validate_json(content)
