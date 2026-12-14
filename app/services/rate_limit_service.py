"""DB-backed rate limiting for serverless deployments."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import text
from sqlalchemy.orm import Session


@dataclass(frozen=True)
class RateLimitResult:
    allowed: bool
    remaining: int
    reset_at: datetime


def check_rate_limit(
    db: Session,
    *,
    key: str,
    limit: int,
    window_seconds: int,
    now: datetime | None = None,
) -> RateLimitResult:
    current = now or datetime.now(timezone.utc)
    if limit <= 0 or window_seconds <= 0:
        return RateLimitResult(allowed=True, remaining=max(0, limit), reset_at=current)

    epoch = int(current.replace(microsecond=0).timestamp())
    bucket_epoch = epoch - (epoch % window_seconds)
    bucket_start = datetime.fromtimestamp(bucket_epoch, tz=timezone.utc)
    reset_at = bucket_start + timedelta(seconds=window_seconds)

    bind = db.get_bind()
    if bind is None:
        raise RuntimeError("Database bind is unavailable for rate limiting")

    dialect = bind.dialect.name
    if dialect == "postgresql":
        stmt = text(
            """
            INSERT INTO rate_limit_buckets (bucket_key, window_start, count, updated_at)
            VALUES (:key, :window_start, 1, :now)
            ON CONFLICT (bucket_key, window_start)
            DO UPDATE SET count = rate_limit_buckets.count + 1, updated_at = EXCLUDED.updated_at
            RETURNING count
            """
        )
        with bind.begin() as conn:
            count = int(conn.execute(stmt, {"key": key, "window_start": bucket_start, "now": current}).scalar_one())
    else:
        # SQLite/test fallback: atomic update-then-insert in its own transaction.
        update = text(
            """
            UPDATE rate_limit_buckets
            SET count = count + 1, updated_at = :now
            WHERE bucket_key = :key AND window_start = :window_start
            """
        )
        select_count = text(
            "SELECT count FROM rate_limit_buckets WHERE bucket_key=:key AND window_start=:window_start"
        )
        insert = text(
            """
            INSERT INTO rate_limit_buckets (bucket_key, window_start, count, updated_at)
            VALUES (:key, :window_start, 1, :now)
            """
        )
        with bind.begin() as conn:
            result = conn.execute(update, {"key": key, "window_start": bucket_start, "now": current})
            if result.rowcount and result.rowcount > 0:
                count = int(conn.execute(select_count, {"key": key, "window_start": bucket_start}).scalar_one())
            else:
                try:
                    conn.execute(insert, {"key": key, "window_start": bucket_start, "now": current})
                    count = 1
                except Exception:
                    # Lost race: row now exists, increment it.
                    conn.execute(update, {"key": key, "window_start": bucket_start, "now": current})
                    count = int(conn.execute(select_count, {"key": key, "window_start": bucket_start}).scalar_one())

    remaining = max(0, limit - count)
    return RateLimitResult(allowed=count <= limit, remaining=remaining, reset_at=reset_at)
