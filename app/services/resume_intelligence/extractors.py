"""File-format-specific text extraction."""

from abc import ABC, abstractmethod
from pathlib import Path

from docx import Document
from pypdf import PdfReader


class ResumeExtractionError(ValueError):
    """Raised when a document cannot yield usable text."""


class BaseResumeExtractor(ABC):
    """Interface implemented by each supported document extractor."""

    @abstractmethod
    def extract_text(self, file_path: Path) -> str:
        raise NotImplementedError


class PDFExtractor(BaseResumeExtractor):
    def extract_text(self, file_path: Path) -> str:
        try:
            reader = PdfReader(str(file_path))
            text = "\n".join(page.extract_text() or "" for page in reader.pages).strip()
        except Exception as exc:
            raise ResumeExtractionError("The PDF is malformed or unreadable") from exc
        if not text:
            raise ResumeExtractionError("The PDF contains no extractable text; scanned PDFs are unsupported")
        return text


class DOCXExtractor(BaseResumeExtractor):
    def extract_text(self, file_path: Path) -> str:
        try:
            document = Document(str(file_path))
            text = "\n".join(paragraph.text for paragraph in document.paragraphs).strip()
        except Exception as exc:
            raise ResumeExtractionError("The DOCX is malformed or unreadable") from exc
        if not text:
            raise ResumeExtractionError("The DOCX contains no extractable text")
        return text
