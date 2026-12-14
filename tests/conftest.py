from __future__ import annotations

import os
import tempfile
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import JSON, Text, create_engine, event, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from sqlalchemy.schema import CreateColumn

os.environ.setdefault("JWT_SECRET_KEY", "test-jwt-secret-key-for-local-tests")
os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///:memory:")

# Keep Postgres JSONB columns working in the local SQLite test schema.
@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, _compiler, **_kw):
    return "JSON"


from app.config import get_settings
from app.database import Base, get_db
from app.main import app


def _sqlite_safe_metadata():
    # Test-only: SQLite cannot parse Postgres-specific casts like ::jsonb in server defaults.
    # Production schema/migrations remain Postgres-native. Restore after DDL emission.
    originals = []
    for table in Base.metadata.tables.values():
        for column in table.columns:
            default = getattr(column.server_default, "arg", None)
            if hasattr(default, "text") and "::jsonb" in default.text:
                originals.append((column, column.server_default))
                column.server_default = text(default.text.replace("::jsonb", ""))
    return Base.metadata, originals


def _restore_metadata(originals):
    for column, default in originals:
        column.server_default = default


@pytest.fixture()
def db_session():
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    TestingSessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    metadata, originals = _sqlite_safe_metadata()
    try:
        metadata.create_all(bind=engine)
    finally:
        _restore_metadata(originals)
    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()
        _sqlite_safe_metadata_drop, originals2 = _sqlite_safe_metadata()
        try:
            _sqlite_safe_metadata_drop.drop_all(bind=engine)
        finally:
            _restore_metadata(originals2)
        engine.dispose()


@pytest.fixture()
def client(db_session, monkeypatch, tmp_path):
    monkeypatch.setenv("JWT_SECRET_KEY", "test-jwt-secret-key-for-local-tests")
    monkeypatch.setenv("SUPABASE_URL", "")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "")
    monkeypatch.setenv("RESUME_STORAGE_DIR", str(tmp_path / "resumes"))
    monkeypatch.setenv("DB_USE_NULL_POOL", "false")
    get_settings.cache_clear()

    def override_get_db():
        try:
            yield db_session
        finally:
            pass

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    get_settings.cache_clear()
