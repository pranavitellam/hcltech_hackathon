"""Application settings, read from environment variables (and the repo .env when run locally)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/app/core/config.py -> repository root (two levels above backend/).
# Inside the Docker image the layout is /app/app/core, so this resolves to "/" and
# no .env is read there; docker-compose passes the environment instead.
_REPO_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=_REPO_ROOT / ".env", env_file_encoding="utf-8", extra="ignore"
    )

    app_env: str = "development"

    database_url: str
    migration_database_url: str | None = None

    pan_encryption_key: str = ""
    pan_hmac_key: str = ""
    jwt_secret: str = ""
    access_token_minutes: int = 15
    refresh_token_days: int = 7
    # A rotated refresh token presented again within this window is treated as a
    # benign race (two tabs refreshing at once): 409, retry. After it: reuse, revoke all.
    refresh_reuse_grace_seconds: int = 30
    login_max_failures: int = 5
    login_lock_minutes: int = 15

    openai_api_key: str = ""
    openai_chat_model: str = "gpt-4o-mini"
    openai_embedding_model: str = "text-embedding-3-small"
    openai_embedding_dimensions: int = 1536
    ai_timeout_seconds: float = 8.0
    ai_enabled: bool = True

    payment_adapter_mode: str = Field(default="success", pattern="^(success|fail)$")
    otp_adapter_mode: str = Field(default="success", pattern="^(success|fail)$")
    mock_otp_code: str = "123456"

    upload_dir: str = "./uploads"
    max_upload_mb: int = 5
    allowed_upload_types: str = "application/pdf,image/jpeg,image/png"

    demo_today: str | None = None
    cors_origins: str = "http://localhost:5173"

    @property
    def upload_path(self) -> Path:
        path = Path(self.upload_dir)
        if path.is_absolute():
            return path
        base = _REPO_ROOT if (_REPO_ROOT / "docker-compose.yml").exists() else Path.cwd()
        return (base / path).resolve()

    @property
    def sqlalchemy_url(self) -> str:
        return to_sqlalchemy_url(self.database_url)

    @property
    def is_production(self) -> bool:
        return self.app_env.lower() == "production"

    def check_secrets(self) -> None:
        """Fail at startup, with a clear message, rather than on the first sign-up."""
        from cryptography.fernet import Fernet

        missing = [n for n in ("pan_encryption_key", "pan_hmac_key", "jwt_secret") if not getattr(self, n)]
        if missing:
            raise RuntimeError(f"Missing settings: {', '.join(n.upper() for n in missing)} (see .env.example)")
        try:
            Fernet(self.pan_encryption_key.encode())
        except ValueError as exc:
            raise RuntimeError("PAN_ENCRYPTION_KEY is not a valid Fernet key (see README)") from exc
        if len(self.jwt_secret) < 32:
            raise RuntimeError("JWT_SECRET must be at least 32 characters")


def to_sqlalchemy_url(url: str) -> str:
    """postgresql://... -> postgresql+psycopg://... (psycopg 3 driver)."""
    for prefix in ("postgresql://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


@lru_cache
def get_settings() -> Settings:
    return Settings()
