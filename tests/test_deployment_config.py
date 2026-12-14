from app.config import get_settings
from app.database import create_db_engine, _connect_args


def test_get_cors_allowed_origins_parses_and_trims(monkeypatch):
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", "http://localhost:5173, https://app.example.com/,https://preview.example.com")
    get_settings.cache_clear()
    settings = get_settings()
    assert settings.get_cors_allowed_origins() == [
        "http://localhost:5173",
        "https://app.example.com/",
        "https://preview.example.com",
    ]
    get_settings.cache_clear()


def test_database_url_normalized_to_psycopg(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@localhost:5432/db")
    monkeypatch.delenv("DB_USE_NULL_POOL", raising=False)
    get_settings.cache_clear()
    settings = get_settings()
    assert settings.get_database_url().startswith("postgresql+psycopg://")
    get_settings.cache_clear()


def test_serverless_engine_uses_null_pool(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@localhost:5432/db")
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.delenv("DB_USE_NULL_POOL", raising=False)
    get_settings.cache_clear()
    settings = get_settings()
    engine = create_db_engine(settings)
    assert engine is not None
    assert engine.pool.__class__.__name__ == "NullPool"
    assert _connect_args(settings, settings.get_database_url()) == {"prepare_threshold": None}
    engine.dispose()
    get_settings.cache_clear()
