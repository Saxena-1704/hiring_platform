"""Application configuration loaded from environment variables."""

from functools import lru_cache
import os
from urllib.parse import urlsplit

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings for the application and database."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = Field(default="development", validation_alias="APP_ENV")
    database_url: str | None = Field(
        default=None,
        validation_alias=AliasChoices("DATABASE_URL", "database_url"),
    )
    db_pool_size: int = Field(default=5, validation_alias="DB_POOL_SIZE")
    db_max_overflow: int = Field(default=10, validation_alias="DB_MAX_OVERFLOW")
    db_pool_timeout: int = Field(default=30, validation_alias="DB_POOL_TIMEOUT")
    db_pool_recycle: int = Field(default=1800, validation_alias="DB_POOL_RECYCLE")
    db_use_null_pool: bool | None = Field(default=None, validation_alias="DB_USE_NULL_POOL")
    db_prepare_threshold: int | None = Field(default=None, validation_alias="DB_PREPARE_THRESHOLD")
    jwt_secret_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices("JWT_SECRET_KEY", "jwt_secret_key"),
    )
    jwt_algorithm: str = Field(default="HS256", validation_alias="JWT_ALGORITHM")
    access_token_expire_minutes: int = Field(
        default=30,
        validation_alias="ACCESS_TOKEN_EXPIRE_MINUTES",
    )
    resume_storage_dir: str = Field(default="storage/resumes", validation_alias="RESUME_STORAGE_DIR")
    resume_max_file_size: int = Field(default=5 * 1024 * 1024, validation_alias="RESUME_MAX_FILE_SIZE")
    resume_signed_url_ttl_seconds: int = Field(default=300, validation_alias="RESUME_SIGNED_URL_TTL_SECONDS")
    resume_upload_url_ttl_seconds: int = Field(default=600, validation_alias="RESUME_UPLOAD_URL_TTL_SECONDS")
    supabase_url: str | None = Field(default=None, validation_alias="SUPABASE_URL")
    supabase_service_role_key: str | None = Field(default=None, validation_alias="SUPABASE_SERVICE_ROLE_KEY")
    supabase_resume_bucket: str = Field(default="resumes", validation_alias="SUPABASE_RESUME_BUCKET")
    groq_api_key: str | None = Field(default=None, validation_alias="GROQ_API_KEY")
    groq_model: str | None = Field(default=None, validation_alias="GROQ_MODEL")
    groq_timeout_seconds: float = Field(default=20.0, validation_alias="GROQ_TIMEOUT_SECONDS")
    groq_max_retries: int = Field(default=2, validation_alias="GROQ_MAX_RETRIES")
    resume_max_extracted_text_chars: int = Field(default=120000, validation_alias="RESUME_MAX_EXTRACTED_TEXT_CHARS")
    livekit_url: str | None = Field(default=None, validation_alias="LIVEKIT_URL")
    livekit_api_key: str | None = Field(default=None, validation_alias="LIVEKIT_API_KEY")
    livekit_api_secret: str | None = Field(default=None, validation_alias="LIVEKIT_API_SECRET")
    livekit_agent_name: str = Field(default="hiring-interviewer", validation_alias="LIVEKIT_AGENT_NAME")
    livekit_token_ttl_seconds: int = Field(default=300, validation_alias="LIVEKIT_TOKEN_TTL_SECONDS")
    internal_api_secret: str | None = Field(default=None, validation_alias="INTERNAL_API_SECRET")
    livekit_dev_bypass_start_window: bool = Field(
        default=False,
        validation_alias="LIVEKIT_DEV_BYPASS_START_WINDOW",
    )
    livekit_dev_allow_reconnect: bool = Field(
        default=False,
        validation_alias="LIVEKIT_DEV_ALLOW_RECONNECT",
    )
    livekit_dev_force_new_dispatch: bool = Field(
        default=False,
        validation_alias="LIVEKIT_DEV_FORCE_NEW_DISPATCH",
    )
    cors_allowed_origins: str = Field(
        default="http://localhost:5173",
        validation_alias="CORS_ALLOWED_ORIGINS",
    )
    public_interview_rate_limit_count: int = Field(default=10, validation_alias="PUBLIC_INTERVIEW_RATE_LIMIT_COUNT")
    public_interview_rate_limit_window_seconds: int = Field(
        default=3600,
        validation_alias="PUBLIC_INTERVIEW_RATE_LIMIT_WINDOW_SECONDS",
    )

    @field_validator("cors_allowed_origins")
    @classmethod
    def _validate_cors_origins(cls, value: str) -> str:
        origins = [origin.strip() for origin in value.split(",") if origin.strip()]
        if not origins:
            raise ValueError("CORS_ALLOWED_ORIGINS must contain at least one origin")
        for origin in origins:
            if origin == "*":
                raise ValueError("CORS_ALLOWED_ORIGINS must not contain wildcard origins")
            parsed = urlsplit(origin)
            if parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.path not in {"", "/"}:
                raise ValueError(f"Invalid CORS origin: {origin}")
        return ",".join(origins)

    def get_cors_allowed_origins(self) -> list[str]:
        return [origin.strip() for origin in self.cors_allowed_origins.split(",") if origin.strip()]

    def is_serverless(self) -> bool:
        return bool(os.getenv("VERCEL") or os.getenv("AWS_LAMBDA_FUNCTION_NAME"))

    def should_use_null_pool(self) -> bool:
        if self.db_use_null_pool is not None:
            return self.db_use_null_pool
        return self.is_serverless()

    def get_database_url(self) -> str | None:
        """Return DATABASE_URL, or construct one from PostgreSQL env vars."""
        if self.database_url:
            return self._normalize_database_url(self.database_url)

        host = os.getenv("POSTGRES_HOST")
        port = os.getenv("POSTGRES_PORT", "5432")
        database = os.getenv("POSTGRES_DB")
        username = os.getenv("POSTGRES_USER")
        password = os.getenv("POSTGRES_PASSWORD")
        if all((host, database, username, password)):
            from sqlalchemy.engine import URL

            return URL.create(
                "postgresql+psycopg",
                username=username,
                password=password,
                host=host,
                port=int(port),
                database=database,
            ).render_as_string(hide_password=False)
        return None

    @staticmethod
    def _normalize_database_url(url: str) -> str:
        if url.startswith("postgres://"):
            return "postgresql+psycopg://" + url[len("postgres://"):]
        if url.startswith("postgresql://"):
            return "postgresql+psycopg://" + url[len("postgresql://"):]
        return url


@lru_cache
def get_settings() -> Settings:
    return Settings()
