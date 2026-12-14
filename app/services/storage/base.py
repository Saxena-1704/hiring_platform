"""Storage abstraction for resume files."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True)
class StoredObject:
    key: str
    bucket: str
    size: int | None = None
    content_type: str | None = None
    etag: str | None = None


class BaseStorage(Protocol):
    """Minimal object-storage contract used by resume services."""

    def upload_bytes(self, *, key: str, content: bytes, content_type: str, upsert: bool = False) -> StoredObject: ...

    def download_bytes(self, key: str) -> bytes: ...

    def delete(self, key: str) -> None: ...

    def exists(self, key: str) -> bool: ...

    def get_metadata(self, key: str) -> StoredObject | None: ...

    def create_signed_upload(self, *, key: str, content_type: str, upsert: bool = False) -> dict[str, Any]: ...

    def create_signed_download(self, *, key: str, expires_in: int, download_name: str | None = None) -> str: ...
