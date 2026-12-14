"""Password hashing, JWT access tokens, and logout token revocation."""

from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

import bcrypt
from fastapi import HTTPException, status
from fastapi.security import HTTPBearer
from jose import JWTError, jwt
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.revoked_token import RevokedToken


http_bearer = HTTPBearer()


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


def _purge_expired_revocations(db: Session, now: datetime | None = None) -> None:
    now = now or datetime.now(timezone.utc)
    db.execute(delete(RevokedToken).where(RevokedToken.expires_at <= now))


def decode_access_token(token: str, db: Session | None = None) -> dict[str, Any]:
    """Decode and validate an access token, including persistent revocation."""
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
    if db is not None:
        _purge_expired_revocations(db)
        revoked = db.get(RevokedToken, str(jti))
        if revoked is not None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Token has been revoked",
                headers={"WWW-Authenticate": "Bearer"},
            )
    return payload


def revoke_access_token(token: str, db: Session) -> None:
    """Persist token revocation until natural expiration."""
    payload = decode_access_token(token, db=db)
    expiry = datetime.fromtimestamp(float(payload["exp"]), tz=timezone.utc)
    jti = str(payload["jti"])
    existing = db.get(RevokedToken, jti)
    if existing is None:
        db.add(
            RevokedToken(
                jti=jti,
                user_id=int(payload["sub"]) if str(payload.get("sub", "")).isdigit() else None,
                expires_at=expiry,
            )
        )
        db.commit()
