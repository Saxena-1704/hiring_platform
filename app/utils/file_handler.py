from __future__ import annotations

import hashlib
import io
from pathlib import Path
import re
import uuid
import zipfile

from app.config import get_settings
from app.services.storage.base import BaseStorage, StoredObject
from app.services.storage.local_storage import LocalFileStorage, LocalStorageNotFoundError
from app.services.storage.supabase_storage import StorageError, StorageNotFoundError, SupabaseStorage


class InvalidResumeFile(ValueError):
    """Raised for unsupported, oversized, or malformed uploads."""


class ResumeStorageError(RuntimeError):
    pass


class ResumeStorage:
    """Store resume bytes and expose storage keys (never public URLs)."""

    allowed_extensions = {".pdf", ".docx"}
    allowed_content_types = {
        ".pdf": {"application/pdf"},
        ".docx": {
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "application/octet-stream",
        },
    }

    def __init__(
        self,
        root: str | Path | None = None,
        max_size: int | None = None,
        backend: BaseStorage | None = None,
    ) -> None:
        settings = get_settings()
        self.root = Path(root or settings.resume_storage_dir).resolve()
        self.max_size = max_size or settings.resume_max_file_size
        self.backend = backend or self._default_backend(settings)

    def _default_backend(self, settings) -> BaseStorage:
        if settings.supabase_url and settings.supabase_service_role_key:
            return SupabaseStorage.from_settings(settings)
        if settings.is_serverless():
            raise RuntimeError(
                "Resume storage requires SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY in serverless deployments"
            )
        return LocalFileStorage(self.root)

    @classmethod
    def validate_upload(cls, *, filename: str, content: bytes, max_size: int, content_type: str | None = None) -> str:
        safe_name = Path(filename or "").name
        extension = Path(safe_name).suffix.casefold()
        if extension not in cls.allowed_extensions:
            raise InvalidResumeFile("Only PDF and DOCX resumes are supported")
        if not content or len(content) > max_size:
            raise InvalidResumeFile("Resume file is empty or exceeds the file size limit")
        if content_type:
            normalized = content_type.split(";", 1)[0].strip().lower()
            if normalized and normalized not in cls.allowed_content_types[extension]:
                raise InvalidResumeFile("Resume content type is not allowed")
        if not cls._content_matches(extension, content):
            raise InvalidResumeFile("Resume content does not match its supported file type")
        return extension

    def save_upload(self, filename: str, content: bytes, *, content_type: str | None = None) -> tuple[str, Path | None]:
        extension = self.validate_upload(filename=filename, content=content, max_size=self.max_size, content_type=content_type)
        key = f"{uuid.uuid4().hex}{extension}"
        mime = content_type or ("application/pdf" if extension == ".pdf" else "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
        self.backend.upload_bytes(key=key, content=content, content_type=mime, upsert=False)
        local_path = None
        if isinstance(self.backend, LocalFileStorage):
            local_path = self.backend._path(key)
        return key, local_path

    def delete(self, file_url: str) -> None:
        key = self.safe_key(file_url)
        try:
            self.backend.delete(key)
        except (StorageNotFoundError, LocalStorageNotFoundError):
            return

    def download_bytes(self, file_url: str) -> bytes:
        key = self.safe_key(file_url)
        try:
            return self.backend.download_bytes(key)
        except (StorageNotFoundError, LocalStorageNotFoundError) as exc:
            raise FileNotFoundError("Resume file not found") from exc

    def get_metadata(self, file_url: str) -> StoredObject | None:
        key = self.safe_key(file_url)
        return self.backend.get_metadata(key)

    def path_for(self, file_url: str) -> Path:
        """Legacy local-path accessor for local backend only."""
        if not isinstance(self.backend, LocalFileStorage):
            raise InvalidResumeFile("Resume file path is unavailable for remote storage")
        return self.backend._path(file_url)

    def _safe_path(self, file_url: str) -> Path:
        # Backward-compatible alias used by existing tests/internal callers.
        return self.path_for(file_url)

    @staticmethod
    def safe_key(key: str) -> str:
        raw = (key or "").strip()
        if not raw or "\\" in raw or raw.startswith("/"):
            raise InvalidResumeFile("Invalid stored resume key")
        parts = raw.split("/")
        if any(part in {"", ".", ".."} for part in parts):
            raise InvalidResumeFile("Invalid stored resume key")
        name = parts[-1]
        if not re.fullmatch(r"[A-Za-z0-9._-]+\.(pdf|docx)", name):
            raise InvalidResumeFile("Invalid stored resume key")
        if len(parts) == 1:
            return name
        # allow server-generated candidate-scoped keys: resumes/candidates/<id>/<file>
        if len(parts) == 4 and parts[0] == "resumes" and parts[1] == "candidates" and parts[2].isdigit():
            return raw
        raise InvalidResumeFile("Invalid stored resume key")

    @staticmethod
    def candidate_key_prefix(candidate_id: int) -> str:
        return f"resumes/candidates/{int(candidate_id)}/"

    def key_belongs_to_candidate(self, key: str, candidate_id: int) -> bool:
        safe = self.safe_key(key)
        return safe.startswith(self.candidate_key_prefix(candidate_id))

    @staticmethod
    def content_type_for_name(filename: str) -> str:
        extension = Path(filename).suffix.casefold()
        return "application/pdf" if extension == ".pdf" else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

    def create_signed_upload(self, *, filename: str, content_type: str | None = None, candidate_id: int | None = None) -> dict[str, object]:
        safe_name = Path(filename or "").name
        ext = Path(safe_name).suffix.casefold()
        if ext not in self.allowed_extensions:
            raise InvalidResumeFile("Only PDF and DOCX resumes are supported")
        mime = content_type or self.content_type_for_name(safe_name)
        normalized = mime.split(";", 1)[0].strip().lower()
        if normalized not in self.allowed_content_types[ext]:
            raise InvalidResumeFile("Resume content type is not allowed")
        prefix = f"resumes/candidates/{candidate_id}" if candidate_id is not None else "resumes"
        key = f"{prefix}/{uuid.uuid4().hex}{ext}"
        try:
            signed = self.backend.create_signed_upload(key=key, content_type=normalized, upsert=False)
        except NotImplementedError as exc:
            raise StorageError("Signed uploads are not configured for this storage backend") from exc
        signed["key"] = key
        signed["content_type"] = normalized
        signed["file_name"] = safe_name
        return signed

    def create_signed_download(self, *, key: str, expires_in: int, download_name: str | None) -> str:
        try:
            return self.backend.create_signed_download(key=self.safe_key(key), expires_in=expires_in, download_name=download_name)
        except NotImplementedError as exc:
            raise StorageError("Signed downloads are not configured for this storage backend") from exc

    def verify_uploaded_object(self, *, key: str, candidate_id: int, original_file_name: str, content_type: str | None = None) -> dict[str, object]:
        safe_key = self.safe_key(key)
        if not self.key_belongs_to_candidate(safe_key, candidate_id):
            raise InvalidResumeFile("Resume upload key is not authorized for this candidate")
        ext = Path(original_file_name or "").suffix.casefold() or Path(safe_key).suffix.casefold()
        if ext not in self.allowed_extensions:
            raise InvalidResumeFile("Only PDF and DOCX resumes are supported")
        if not safe_key.lower().endswith(ext):
            raise InvalidResumeFile("Uploaded object type does not match the requested file")
        meta = self.get_metadata(safe_key)
        if meta is None:
            raise InvalidResumeFile("Uploaded resume object was not found")
        if meta.size is not None and meta.size > self.max_size:
            self.delete(safe_key)
            raise InvalidResumeFile("Resume file is empty or exceeds the file size limit")
        content = self.download_bytes(safe_key)
        actual_ext = self.validate_upload(filename=original_file_name or Path(safe_key).name, content=content, max_size=self.max_size, content_type=content_type)
        if not safe_key.lower().endswith(actual_ext):
            self.delete(safe_key)
            raise InvalidResumeFile("Uploaded object type does not match its content")
        return {
            "key": safe_key,
            "size": len(content),
            "content_type": meta.content_type or content_type or self.content_type_for_name(original_file_name),
            "file_hash": __import__("hashlib").sha256(content).hexdigest(),
        }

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


def is_safe_local_resume_path(path: Path, *, root: Path) -> bool:
    try:
        resolved = path.resolve()
        root_resolved = root.resolve()
    except OSError:
        return False
    return root_resolved == resolved or root_resolved in resolved.parents


_storage: ResumeStorage | None = None


def get_resume_storage() -> ResumeStorage:
    global _storage
    if _storage is None:
        _storage = ResumeStorage()
    return _storage


async def store_resume_upload(*, upload, content: bytes, candidate_id: int) -> StoredObject:
    storage = get_resume_storage()
    extension = storage.validate_upload(filename=upload.filename or "resume", content=content, max_size=storage.max_size, content_type=upload.content_type)
    key = f"resumes/candidates/{candidate_id}/{uuid.uuid4().hex}{extension}"
    content_type = upload.content_type or storage.content_type_for_name(upload.filename or f"resume{extension}")
    storage.backend.upload_bytes(key=key, content=content, content_type=content_type, upsert=False)
    return StoredObject(key=key, bucket=getattr(storage.backend, "bucket", "local"), size=len(content), content_type=content_type)


def delete_stored_resume(key: str) -> None:
    get_resume_storage().delete(key)


def download_resume_bytes(key: str) -> bytes:
    return get_resume_storage().download_bytes(key)


def file_hash(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()
