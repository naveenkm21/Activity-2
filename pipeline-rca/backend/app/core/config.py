"""Application settings, loaded from environment variables / .env. Never hardcode secrets."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_ROOT = Path(__file__).resolve().parents[2]
DEV_JWT_SECRET = "dev-only-change-me-please-0123456789abcdef"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(BACKEND_ROOT / ".env", BACKEND_ROOT.parent / ".env"),
                                      env_file_encoding="utf-8", extra="ignore")

    app_name: str = "PipelineRCA"
    environment: str = "development"
    log_level: str = "INFO"

    # Database: PostgreSQL in production / docker; SQLite allowed for zero-setup local runs and tests.
    database_url: str = f"sqlite:///{(BACKEND_ROOT / 'data' / 'app.db').as_posix()}"
    auto_create_schema: bool = True  # dev convenience; production should use `alembic upgrade head`

    # Auth
    jwt_secret: str = Field(default=DEV_JWT_SECRET, min_length=32)
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60 * 12

    # CORS
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"

    # Storage
    data_dir: Path = BACKEND_ROOT / "data"
    max_upload_bytes: int = 5 * 1024 * 1024
    max_files_per_upload: int = 20

    # LLM provider: none | ollama | openai_compatible
    llm_provider: str = "none"
    llm_model: str = "qwen2.5:3b-instruct"
    llm_base_url: str = "http://localhost:11434"
    llm_api_key: str | None = None  # only for openai_compatible; never returned by the API
    llm_timeout_seconds: float = 60.0
    llm_temperature: float = 0.0
    # Let users point the server at their own LLM endpoint from Settings. Convenient locally; disable in
    # shared deployments (the server would make requests to user-supplied URLs).
    allow_user_llm_endpoints: bool = True

    # Embeddings: bge | hashing | auto (try bge, fall back to hashing)
    embedding_provider: str = "auto"
    embedding_model: str = "BAAI/bge-small-en-v1.5"

    # Diagnostic SQL
    diagnostic_row_limit: int = 200
    diagnostic_timeout_seconds: float = 10.0

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def upload_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def warehouse_dir(self) -> Path:
        return self.data_dir / "warehouses"

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    if s.environment == "production" and s.jwt_secret == DEV_JWT_SECRET:
        raise RuntimeError("JWT_SECRET must be set to a random value of at least 32 characters in production")
    s.data_dir.mkdir(parents=True, exist_ok=True)
    s.upload_dir.mkdir(parents=True, exist_ok=True)
    s.warehouse_dir.mkdir(parents=True, exist_ok=True)
    return s
