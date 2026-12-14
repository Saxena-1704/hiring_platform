"""Local file storage (dev/test fallback)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.services.storage.base import StoredObject


class LocalStorageNotFoundError(FileNotFoundError):
    pass


@dataclass
class LocalFileStorage:
    root: Path

    def __post_init__(self) -> None:
        self.root = Path(self.root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        path = (self.root / Path(key).name).resolve()
        if path.parent != self.root:
            raise ValueError("Invalid storage key")
        return path

    def upload_bytes(self, *, key: str, content: bytes, content_type: str, upsert: bool = False) -> StoredObject:
        path = self._path(key)
        if path.exists() and not upsert:
            raise FileExistsError("Object already exists")
        path.write_bytes(content)
        return StoredObject(key=Path(key).name, bucket="local", size=len(content), content_type=content_type)

    def download_bytes(self, key: str) -> bytes:
        path = self._path(key)
        if not path.exists():
            raise LocalStorageNotFoundError("Storage object not found")
        return path.read_bytes()

    def delete(self, key: str) -> None:
        path = self._path(key)
        if path.exists():
            path.unlink()

    def exists(self, key: str) -> bool:
        return self._path(key).exists()

    def get_metadata(self, key: str) -> StoredObject | None:
        path = self._path(key)
        if not path.exists():
            return None
        return StoredObject(key=Path(key).name, bucket="local", size=path.stat().st_size, content_type=None)

    def create_signed_upload(self, *, key: str, content_type: str, upsert: bool = False) -> dict[str, Any]:
        raise NotImplementedError("Signed uploads are not supported for local storage")

    def create_signed_download(self, *, key: str, expires_in: int, download_name: str | None = None) -> str:
        raise NotImplementedError("Signed download URLs are not supported for local storage")
