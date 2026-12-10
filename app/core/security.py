"""Password hashing, JWT access tokens, and logout token revocation."""

from datetime import datetime, timedelta, timezone
from threading import RLock
from typing import Any
from uuid import uuid4

import bcrypt
from fastapi import HTTPException, status
from fastapi.security import HTTPBearer
from jose import JWTError, jwt

from app.config import get_settings


http_bearer = HTTPBearer()

# The database schema has no token/session table. Revocation is therefore
# process-local and expires automatically with each token. A shared Redis or
# database-backed denylist should replace this for multi-worker deployments.
_revoked_tokens: dict[str, datetime] = {}
_revocation_lock = RLock()


def _jwt_secret() -> str:
    secret = get_settings().jwt_secret_key
    if not secret:
        raise RuntimeError("JWT_SECRET_KEY must be configured")
    return secret


def hash_password(password: str) -> str:
    """Hash a password with bcrypt."""
    if len(password.encode("utf-8")) > 72:
        raise ValueError("bcrypt passwords must be 72 bytes or fewer")
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plaintext password against a bcrypt hash."""
    try:
        return bcrypt.checkpw(plain_password.encode("utf-8"), password_hash.encode("utf-8"))
    except (ValueError, TypeError):
        return False


def create_access_token(subject: int, user_type: str) -> str:
    """Create a signed JWT access token for a user."""
    settings = get_settings()
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=settings.access_token_expire_minutes)
    payload = {
        "sub": str(subject),
        "user_type": user_type,
        "type": "access",
        "jti": str(uuid4()),
        "iat": datetime.now(timezone.utc),
        "exp": expires_at,
    }
    return jwt.encode(payload, _jwt_secret(), algorithm=settings.jwt_algorithm)


def _purge_expired_revocations(now: datetime | None = None) -> None:
    now = now or datetime.now(timezone.utc)
    with _revocation_lock:
        expired = [jti for jti, expiry in _revoked_tokens.items() if expiry <= now]
        for jti in expired:
            _revoked_tokens.pop(jti, None)


def decode_access_token(token: str) -> dict[str, Any]:
    """Decode and validate an access token, including in-process revocation."""
    settings = get_settings()
    try:
        payload = jwt.decode(token, _jwt_secret(), algorithms=[settings.jwt_algorithm])
    except (JWTError, RuntimeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Could not validate credentials",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    jti = payload.get("jti")
    if payload.get("type") != "access" or not payload.get("sub") or not jti:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid access token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    _purge_expired_revocations()
    with _revocation_lock:
        if jti in _revoked_tokens:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Token has been revoked",
                headers={"WWW-Authenticate": "Bearer"},
            )
    return payload


def revoke_access_token(token: str) -> None:
    """Revoke a token until its natural expiration time."""
    payload = decode_access_token(token)
    expiry = datetime.fromtimestamp(float(payload["exp"]), tz=timezone.utc)
    with _revocation_lock:
        _revoked_tokens[str(payload["jti"])] = expiry
