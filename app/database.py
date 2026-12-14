"""SQLAlchemy engine, session factory, and declarative base."""

from collections.abc import Generator

from sqlalchemy import create_engine
from sqlalchemy.engine import URL, make_url
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import NullPool

from app.config import Settings, get_settings


class Base(DeclarativeBase):
    """Base class for all ORM models."""


def _connect_args(settings: Settings, database_url: str) -> dict[str, object]:
    if not database_url.startswith("postgresql+psycopg"):
        return {}
    prepare_threshold = settings.db_prepare_threshold
    if prepare_threshold is None and settings.should_use_null_pool():
        # Supabase transaction pooler (pgbouncer transaction mode) is incompatible with
        # server-side prepared statements in psycopg.
        return {"prepare_threshold": None}
    if prepare_threshold is not None:
        return {"prepare_threshold": prepare_threshold}
    return {}


def create_db_engine(settings: Settings | None = None):
    settings = settings or get_settings()
    database_url = settings.get_database_url()
    if not database_url:
        return None
    url = make_url(database_url)
    kwargs: dict[str, object] = {
        "pool_pre_ping": True,
        "connect_args": _connect_args(settings, database_url),
    }
    is_sqlite = url.get_backend_name() == "sqlite"
    if settings.should_use_null_pool() and not is_sqlite:
        kwargs["poolclass"] = NullPool
    elif not is_sqlite:
        kwargs.update(
            {
                "pool_size": settings.db_pool_size,
                "max_overflow": settings.db_max_overflow,
                "pool_timeout": settings.db_pool_timeout,
                "pool_recycle": settings.db_pool_recycle,
            }
        )
    return create_engine(database_url, **kwargs)


settings = get_settings()
engine = create_db_engine(settings)

SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def get_db() -> Generator[Session, None, None]:
    """Yield a database session and always close it after the request."""
    if engine is None:
        raise RuntimeError("DATABASE_URL or PostgreSQL environment variables are required")
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
