"""Centralized application settings loaded from the environment."""

from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.constants import (
    API_V1_PREFIX,
    DEFAULT_PAGE_SIZE,
    MAX_PAGE_SIZE,
    Environment,
)

BASE_DIR = Path(__file__).resolve().parents[2]

# Placeholder used for local development only; refused in production.
DEV_SECRET_KEY = "change-me-in-production-with-a-generated-secret"

#: RFC 7518 requires an HMAC key at least as long as the hash it feeds, so
#: HS256 wants 32 bytes. A shorter key weakens every token the platform
#: issues, and PyJWT warns about it rather than refusing - so this is checked
#: here instead, where it can be caught before a deployment goes out.
MIN_SECRET_KEY_BYTES = 32


class Settings(BaseSettings):
    """Environment driven configuration.

    Values are read from the process environment first and fall back to the
    `.env` file, so containers can override anything without a rebuild.
    Secrets are wrapped in `SecretStr` to keep them out of logs and tracebacks.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # -- Application ----------------------------------------------------
    project_name: str = "Webify API"
    description: str = (
        "Backend API for Webify, a SaaS platform for building personal websites."
    )
    version: str = "0.1.0"
    environment: Environment = Environment.DEVELOPMENT
    debug: bool = True

    # -- API ------------------------------------------------------------
    api_v1_prefix: str = API_V1_PREFIX

    # -- Server ---------------------------------------------------------
    host: str = "127.0.0.1"
    port: int = 8000

    # -- Security -------------------------------------------------------
    secret_key: SecretStr = SecretStr(DEV_SECRET_KEY)
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = 7
    password_min_length: int = 8

    # -- Database -------------------------------------------------------
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_user: str = "postgres"
    postgres_password: SecretStr = SecretStr("postgres")
    postgres_db: str = "webifydb"
    db_echo: bool = False
    db_pool_size: int = 5
    db_max_overflow: int = 10
    db_pool_recycle_seconds: int = 1800

    # -- CORS - provide as a JSON array in `.env` -----------------------
    cors_origins: list[str] = ["http://localhost:3000"]

    # -- Pagination -----------------------------------------------------
    default_page_size: int = DEFAULT_PAGE_SIZE
    max_page_size: int = MAX_PAGE_SIZE

    # -- Translations ---------------------------------------------------
    #: How long a process trusts its in-memory copy of the `translations`
    #: table. A change made through the API is applied to the process that
    #: made it immediately; every other process reloads within this window.
    translation_cache_ttl_seconds: int = 60

    # -- Frontend links -------------------------------------------------
    #: The site password reset links point at. Without it the token is only
    #: written to the log (outside production), which is enough to finish
    #: the flow through the API.
    frontend_url: str | None = None
    password_reset_path: str = "/reset-password"

    # -- Device rules ---------------------------------------------------
    #: Applied only to accounts whose sole role is `customer`; staff work
    #: from many machines and are never limited. 0 means no limit.
    customer_device_limit: int = 0
    #: Whether such an account may be signed in on one device at a time.
    customer_single_session: bool = False

    # -- Uploads --------------------------------------------------------
    #: Where uploaded files are written. They are served back under
    #: `/media` (see `app/main.py`), so the directory must hold nothing else.
    upload_dir: Path = BASE_DIR / "app" / "storage" / "uploads"
    #: Where files only the API may hand out are written: support tickets'
    #: attachments. Never served directly, so never inside `upload_dir`.
    private_upload_dir: Path = BASE_DIR / "app" / "storage" / "private"
    #: The largest file an upload may be, in megabytes, by kind of file.
    #: Each is received in full before it is measured, so keep the reverse
    #: proxy's body limit (nginx `client_max_body_size`) at the largest.
    max_image_size_mb: int = 10
    max_document_size_mb: int = 25
    max_video_size_mb: int = 200

    # -- Logging --------------------------------------------------------
    log_level: str = "INFO"

    # -- Derived values -------------------------------------------------
    # Plain properties rather than computed fields, so credentials never
    # land in `model_dump()` output.

    @property
    def is_production(self) -> bool:
        return self.environment is Environment.PRODUCTION

    @property
    def is_testing(self) -> bool:
        return self.environment is Environment.TESTING

    @property
    def database_url(self) -> str:
        """Async SQLAlchemy DSN used by the application."""
        password = self.postgres_password.get_secret_value()
        return (
            f"postgresql+psycopg://{self.postgres_user}:{password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    @property
    def sync_database_url(self) -> str:
        """Blocking DSN used by Alembic migrations."""
        return self.database_url

    @property
    def docs_url(self) -> str | None:
        """Swagger UI is disabled in production."""
        return None if self.is_production else "/docs"

    @property
    def redoc_url(self) -> str | None:
        return None if self.is_production else "/redoc"

    @property
    def openapi_url(self) -> str | None:
        return None if self.is_production else "/openapi.json"

    # -- Validation -----------------------------------------------------

    @model_validator(mode="after")
    def _enforce_production_safety(self) -> "Settings":
        """Fail fast rather than boot production with development defaults."""
        if not self.is_production:
            return self

        secret = self.secret_key.get_secret_value()

        if secret == DEV_SECRET_KEY:
            raise ValueError("SECRET_KEY must be set to a unique value in production.")
        if len(secret.encode("utf-8")) < MIN_SECRET_KEY_BYTES:
            raise ValueError(
                f"SECRET_KEY must be at least {MIN_SECRET_KEY_BYTES} bytes for "
                f"{self.jwt_algorithm}. Generate one with: "
                'python -c "import secrets; print(secrets.token_urlsafe(64))"'
            )
        if self.debug:
            raise ValueError("DEBUG must be disabled in production.")

        return self


@lru_cache
def get_settings() -> Settings:
    """Cached settings accessor, usable as a FastAPI dependency."""
    return Settings()


settings = get_settings()
