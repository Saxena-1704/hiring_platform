"""Secure local storage for uploaded resume files."""

import io
import uuid
import zipfile
from pathlib import Path

from app.config import get_settings


class InvalidResumeFile(ValueError):
    """Raised for unsupported, oversized, or malformed uploads."""


class ResumeStorage:
    """Store resume bytes below a controlled root and expose only storage keys."""

    allowed_extensions = {".pdf", ".docx"}

    def __init__(self, root: str | Path | None = None, max_size: int | None = None) -> None:
        settings = get_settings()
        self.root = Path(root or settings.resume_storage_dir).resolve()
        self.max_size = max_size or settings.resume_max_file_size
        self.root.mkdir(parents=True, exist_ok=True)

    def save_upload(self, filename: str, content: bytes) -> tuple[str, Path]:
        safe_name = Path(filename or "").name
        extension = Path(safe_name).suffix.casefold()
        if extension not in self.allowed_extensions:
            raise InvalidResumeFile("Only PDF and DOCX resumes are supported")
        if not content or len(content) > self.max_size:
            raise InvalidResumeFile("Resume file is empty or exceeds the file size limit")
        if not self._content_matches(extension, content):
            raise InvalidResumeFile("Resume content does not match its supported file type")
        key = f"{uuid.uuid4().hex}{extension}"
        destination = self._safe_path(key)
        destination.write_bytes(content)
        return key, destination

    def delete(self, file_url: str) -> None:
        path = self._safe_path(file_url)
        if path.exists():
            path.unlink()

    def path_for(self, file_url: str) -> Path:
        return self._safe_path(file_url)

    def _safe_path(self, key: str) -> Path:
        path = (self.root / Path(key).name).resolve()
        if path.parent != self.root:
            raise InvalidResumeFile("Invalid stored resume path")
        return path

    @staticmethod
    def _content_matches(extension: str, content: bytes) -> bool:
        if extension == ".pdf":
            return content.startswith(b"%PDF-")
        if extension == ".docx":
            try:
                with zipfile.ZipFile(io.BytesIO(content)) as archive:
                    names = set(archive.namelist())
                    return "[Content_Types].xml" in names and "word/document.xml" in names
            except zipfile.BadZipFile:
                return False
        return False
