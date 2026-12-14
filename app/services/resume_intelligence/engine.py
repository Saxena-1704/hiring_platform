"""Reusable resume intelligence facade."""

from __future__ import annotations

from pathlib import Path
import tempfile
import logging

from app.config import get_settings
from app.schemas.resume import ParsedResume
from app.services.resume_intelligence.extractors import BaseResumeExtractor, DOCXExtractor, PDFExtractor
from app.services.resume_intelligence.parser import ResumeParser
from app.services.resume_intelligence.providers import GroqResumeProvider, StructuredResumeProvider
from app.services.resume_intelligence.validator import ResumeValidator

logger = logging.getLogger(__name__)


class ResumeIntelligenceEngine:
    """Parse pasted text or supported files independently of recruitment workflow."""

    def __init__(
        self,
        parser=None,
        validator=None,
        extractors: dict[str, BaseResumeExtractor] | None = None,
        structured_provider: StructuredResumeProvider | None = None,
    ) -> None:
        self.parser = parser or ResumeParser()
        self.validator = validator or ResumeValidator()
        self.extractors = extractors or {".pdf": PDFExtractor(), ".docx": DOCXExtractor()}
        if structured_provider is None:
            settings = get_settings()
            if settings.groq_api_key or settings.groq_model:
                structured_provider = GroqResumeProvider()
        self.structured_provider = structured_provider

    @property
    def parser_version(self) -> str:
        return self.structured_provider.parser_version if self.structured_provider else self.parser.parser_version

    def parse_text(self, text: str) -> ParsedResume:
        settings = get_settings()
        max_chars = settings.resume_max_extracted_text_chars
        if len(text) > max_chars:
            text = text[:max_chars]
        provider_name = type(self.structured_provider).__name__ if self.structured_provider else type(self.parser).__name__
        logger.info("Resume intelligence parse started: provider=%s text_chars=%s", provider_name, len(text))
        parsed = self.structured_provider.parse_text(text) if self.structured_provider else self.parser.parse(text)
        validated = self.validator.validate(parsed)
        logger.info(
            "Resume intelligence parse completed: provider=%s skills=%s work_experience=%s projects=%s education=%s",
            provider_name,
            len(validated.skills),
            len(validated.work_experience),
            len(validated.projects),
            len(validated.education),
        )
        return validated

    def parse_file(self, file_path: Path) -> ParsedResume:
        extractor = self.extractors.get(file_path.suffix.casefold())
        if extractor is None:
            raise ValueError("Unsupported resume file type")
        return self.parse_text(extractor.extract_text(file_path))

    def parse_bytes(self, content: bytes, *, filename: str) -> ParsedResume:
        suffix = Path(filename or "resume").suffix.casefold()
        extractor = self.extractors.get(suffix)
        if extractor is None:
            raise ValueError("Unsupported resume file type")
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as handle:
            handle.write(content)
            temp_path = Path(handle.name)
        try:
            return self.parse_text(extractor.extract_text(temp_path))
        finally:
            try:
                temp_path.unlink(missing_ok=True)
            except Exception:
                pass
