"""File-format-specific text extraction."""

from abc import ABC, abstractmethod
from pathlib import Path

from docx import Document
from pypdf import PdfReader

from app.config import get_settings


class ResumeExtractionError(ValueError):
    """Raised when a document cannot yield usable text."""


class BaseResumeExtractor(ABC):
    """Interface implemented by each supported document extractor."""

    @abstractmethod
    def extract_text(self, file_path: Path) -> str:
        raise NotImplementedError

    @staticmethod
    def _limit_text(text: str) -> str:
        max_chars = get_settings().resume_max_extracted_text_chars
        cleaned = (text or "").strip()
        if not cleaned:
            raise ResumeExtractionError("The document contains no extractable text")
        if len(cleaned) > max_chars:
            return cleaned[:max_chars]
        return cleaned


class PDFExtractor(BaseResumeExtractor):
    def extract_text(self, file_path: Path) -> str:
        try:
            reader = PdfReader(str(file_path))
            text = "\n".join((page.extract_text() or "") for page in reader.pages)
        except Exception as exc:
            raise ResumeExtractionError("The PDF is malformed or unreadable") from exc
        text = (text or "").strip()
        if not text:
            raise ResumeExtractionError("The PDF contains no extractable text; scanned PDFs are unsupported")
        return self._limit_text(text)


class DOCXExtractor(BaseResumeExtractor):
    def extract_text(self, file_path: Path) -> str:
        try:
            document = Document(str(file_path))
            text = "\n".join(paragraph.text for paragraph in document.paragraphs)
        except Exception as exc:
            raise ResumeExtractionError("The DOCX is malformed or unreadable") from exc
        text = (text or "").strip()
        if not text:
            raise ResumeExtractionError("The DOCX contains no extractable text")
        return self._limit_text(text)
