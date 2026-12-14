"""Supabase Storage backend for private resume files."""

from __future__ import annotations

from dataclasses import dataclass
import mimetypes
from typing import Any

import httpx

from app.config import Settings, get_settings
from app.services.storage.base import StoredObject


class StorageError(RuntimeError):
    """Raised when the storage backend cannot satisfy a request."""


class StorageNotFoundError(StorageError):
    """Raised when an object does not exist."""


@dataclass
class SupabaseStorage:
    url: str
    service_role_key: str
    bucket: str
    timeout_seconds: float = 20.0

    @classmethod
    def from_settings(cls, settings: Settings | None = None) -> "SupabaseStorage":
        settings = settings or get_settings()
        if not settings.supabase_url or not settings.supabase_service_role_key:
            raise StorageError("Supabase Storage is not configured")
        return cls(
            url=settings.supabase_url.rstrip("/"),
            service_role_key=settings.supabase_service_role_key,
            bucket=settings.supabase_resume_bucket,
        )

    @property
    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.service_role_key}",
            "apikey": self.service_role_key,
        }

    def _object_url(self, key: str) -> str:
        return f"{self.url}/storage/v1/object/{self.bucket}/{key.lstrip('/')}"

    def _request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        headers = kwargs.pop("headers", {})
        merged = {**self._headers, **headers}
        try:
            response = httpx.request(method, url, headers=merged, timeout=self.timeout_seconds, **kwargs)
        except httpx.HTTPError as exc:
            raise StorageError(f"Supabase storage request failed: {exc.__class__.__name__}") from exc
        return response

    @staticmethod
    def _raise_for_status(response: httpx.Response, *, not_found_ok: bool = False) -> None:
        if not_found_ok and response.status_code == 404:
            return
        if response.status_code == 404:
            raise StorageNotFoundError("Storage object not found")
        if response.status_code >= 400:
            detail = response.text[:300]
            raise StorageError(f"Supabase storage error ({response.status_code}): {detail}")

    def upload_bytes(self, *, key: str, content: bytes, content_type: str, upsert: bool = False) -> StoredObject:
        response = self._request(
            "POST" if not upsert else "PUT",
            self._object_url(key),
            headers={"Content-Type": content_type, "x-upsert": "true" if upsert else "false"},
            content=content,
        )
        self._raise_for_status(response)
        meta = self.get_metadata(key)
        return meta or StoredObject(key=key, bucket=self.bucket, size=len(content), content_type=content_type)

    def download_bytes(self, key: str) -> bytes:
        response = self._request("GET", f"{self.url}/storage/v1/object/authenticated/{self.bucket}/{key.lstrip('/')}")
        self._raise_for_status(response)
        return response.content

    def delete(self, key: str) -> None:
        response = self._request(
            "DELETE",
            f"{self.url}/storage/v1/object/{self.bucket}",
            json={"prefixes": [key.lstrip("/")]}
        )
        if response.status_code == 404:
            return
        self._raise_for_status(response, not_found_ok=True)

    def exists(self, key: str) -> bool:
        return self.get_metadata(key) is not None

    def get_metadata(self, key: str) -> StoredObject | None:
        # list API is the most reliable metadata source for private buckets.
        prefix = key.lstrip("/")
        directory, _, name = prefix.rpartition("/")
        response = self._request(
            "POST",
            f"{self.url}/storage/v1/object/list/{self.bucket}",
            json={"prefix": directory, "search": name, "limit": 100, "offset": 0},
        )
        if response.status_code == 404:
            return None
        self._raise_for_status(response)
        payload = response.json()
        if not isinstance(payload, list):
            return None
        for item in payload:
            if not isinstance(item, dict):
                continue
            if item.get("name") != name:
                continue
            metadata = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
            size = metadata.get("size") or item.get("metadata", {}).get("contentLength")
            content_type = metadata.get("mimetype") or mimetypes.guess_type(name)[0]
            return StoredObject(
                key=prefix,
                bucket=self.bucket,
                size=int(size) if isinstance(size, (int, float, str)) and str(size).isdigit() else None,
                content_type=str(content_type) if content_type else None,
                etag=str(item.get("id") or metadata.get("eTag") or "") or None,
            )
        return None

    def create_signed_upload(self, *, key: str, content_type: str, upsert: bool = False) -> dict[str, Any]:
        response = self._request(
            "POST",
            f"{self.url}/storage/v1/object/upload/sign/{self.bucket}/{key.lstrip('/')}",
            json={"upsert": upsert, "contentType": content_type},
        )
        self._raise_for_status(response)
        data = response.json() if response.content else {}
        if not isinstance(data, dict):
            raise StorageError("Supabase signed upload response was invalid")
        token = data.get("token")
        signed_url = data.get("url")
        if not token or not signed_url:
            # Supabase may return path/token shape; normalize.
            path = data.get("path")
            token = data.get("token")
            if path and token:
                signed_url = f"{self.url}/storage/v1/object/upload/sign/{self.bucket}/{path.lstrip('/')}"
        if not token or not signed_url:
            raise StorageError("Supabase signed upload response missing token/url")
        if isinstance(signed_url, str) and signed_url.startswith("/"):
            signed_url = f"{self.url}/storage/v1{signed_url}" if not signed_url.startswith("/storage/v1") else f"{self.url}{signed_url}"
        return {
            "bucket": self.bucket,
            "key": key,
            "token": token,
            "signed_url": signed_url,
            "content_type": content_type,
        }

    def create_signed_download(self, *, key: str, expires_in: int, download_name: str | None = None) -> str:
        payload: dict[str, Any] = {"expiresIn": expires_in}
        if download_name:
            payload["download"] = download_name
        response = self._request(
            "POST",
            f"{self.url}/storage/v1/object/sign/{self.bucket}/{key.lstrip('/')}",
            json=payload,
        )
        self._raise_for_status(response)
        data = response.json() if response.content else {}
        signed = data.get("signedURL") or data.get("signedUrl") if isinstance(data, dict) else None
        if not isinstance(signed, str) or not signed:
            raise StorageError("Supabase signed download response missing signedURL")
        if signed.startswith("/"):
            return f"{self.url}/storage/v1{signed}" if not signed.startswith("/storage/v1") else f"{self.url}{signed}"
        return signed
