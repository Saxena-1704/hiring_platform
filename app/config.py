"""Application configuration loaded from environment variables."""

from functools import lru_cache

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings for the application and database."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str | None = Field(
        default=None,
        validation_alias=AliasChoices("DATABASE_URL", "database_url"),
    )
    db_pool_size: int = Field(default=5, validation_alias="DB_POOL_SIZE")
    db_max_overflow: int = Field(default=10, validation_alias="DB_MAX_OVERFLOW")
    db_pool_timeout: int = Field(default=30, validation_alias="DB_POOL_TIMEOUT")
    db_pool_recycle: int = Field(default=1800, validation_alias="DB_POOL_RECYCLE")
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
    groq_api_key: str | None = Field(default=None, validation_alias="GROQ_API_KEY")
    groq_model: str | None = Field(default=None, validation_alias="GROQ_MODEL")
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

    def get_cors_allowed_origins(self) -> list[str]:
        return [origin.strip() for origin in self.cors_allowed_origins.split(",") if origin.strip()]

    def get_database_url(self) -> str | None:
        """Return DATABASE_URL, or construct one from PostgreSQL env vars."""
        if self.database_url:
            return self.database_url

        import os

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


@lru_cache
def get_settings() -> Settings:
    return Settings()
