"""Reusable resume intelligence facade."""

from pathlib import Path

from app.config import get_settings
from app.schemas.resume import ParsedResume
from app.services.resume_intelligence.extractors import BaseResumeExtractor, DOCXExtractor, PDFExtractor
from app.services.resume_intelligence.parser import ResumeParser
from app.services.resume_intelligence.providers import GroqResumeProvider, StructuredResumeProvider
from app.services.resume_intelligence.validator import ResumeValidator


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
        parsed = self.structured_provider.parse_text(text) if self.structured_provider else self.parser.parse(text)
        return self.validator.validate(parsed)

    def parse_file(self, file_path: Path) -> ParsedResume:
        extractor = self.extractors.get(file_path.suffix.casefold())
        if extractor is None:
            raise ValueError("Unsupported resume file type")
        return self.parse_text(extractor.extract_text(file_path))
