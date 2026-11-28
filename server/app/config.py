from __future__ import annotations

from pathlib import Path
from urllib.parse import urlparse

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _default_env_files() -> tuple[str, ...]:
    files: list[str] = []
    for candidate in (PROJECT_ROOT / ".env", PROJECT_ROOT / ".env.txt"):
        if candidate.exists():
            files.append(str(candidate))
    return tuple(files)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=_default_env_files(),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_origin: str = Field(default="http://localhost:3000", alias="APP_ORIGIN")
    public_webhook_base_url: str = Field(
        default="https://localhost:8000", alias="PUBLIC_WEBHOOK_BASE_URL"
    )
    database_path: str = Field(default="var/cases.sqlite3", alias="DATABASE_PATH")
    arbio_pack_path: str = Field(default="var/arbio-pack", alias="ARBIO_PACK_PATH")
    session_secret: str = Field(default="dev-only-session-secret", alias="SESSION_SECRET")
    session_resume_secret: str = Field(default="", alias="SESSION_RESUME_SECRET")
    session_cookie_name: str = Field(default="arbio_session", alias="SESSION_COOKIE_NAME")
    session_ttl_seconds: int = Field(default=86400, alias="SESSION_TTL_SECONDS")
    transcript_retention_days: int = Field(default=30, alias="TRANSCRIPT_RETENTION_DAYS")
    max_outbound_attempts_per_contact: int = Field(
        default=5, alias="MAX_OUTBOUND_ATTEMPTS_PER_CONTACT"
    )
    worker_poll_interval_seconds: float = Field(
        default=0.5, alias="WORKER_POLL_INTERVAL_SECONDS"
    )
    enable_worker: bool = Field(default=True, alias="ENABLE_WORKER")

    vonage_application_id: str = Field(default="", alias="VONAGE_APPLICATION_ID")
    vonage_private_key_path: str = Field(default="", alias="VONAGE_PRIVATE_KEY_PATH")
    vonage_voice_number: str = Field(default="+49300000000", alias="VONAGE_VOICE_NUMBER")
    vonage_webhook_signature_secret: str = Field(
        default="", alias="VONAGE_WEBHOOK_SIGNATURE_SECRET"
    )

    gradium_api_key: str = Field(default="", alias="GRADIUM_API_KEY")
    gradium_language: str = Field(default="en", alias="GRADIUM_LANGUAGE")
    gradium_voice_id: str = Field(default="", alias="GRADIUM_VOICE_ID")

    google_api_key: str = Field(default="", alias="GOOGLE_API_KEY")
    gemini_model: str = Field(default="gemini-2.5-flash", alias="GEMINI_MODEL")
    gemini_embedding_model: str = Field(
        default="gemini-embedding-001", alias="GEMINI_EMBEDDING_MODEL"
    )

    clickhouse_host: str = Field(default="", alias="CLICKHOUSE_HOST")
    clickhouse_port: int = Field(default=8443, alias="CLICKHOUSE_PORT")
    clickhouse_database: str = Field(default="default", alias="CLICKHOUSE_DATABASE")
    clickhouse_user: str = Field(default="", alias="CLICKHOUSE_USER")
    clickhouse_password: str = Field(default="", alias="CLICKHOUSE_PASSWORD")
    clickhouse_importer_user: str = Field(default="", alias="CLICKHOUSE_IMPORTER_USER")
    clickhouse_importer_password: str = Field(default="", alias="CLICKHOUSE_IMPORTER_PASSWORD")

    resend_api_key: str = Field(default="", alias="RESEND_API_KEY")
    resend_webhook_secret: str = Field(default="", alias="RESEND_WEBHOOK_SECRET")
    email_from: str = Field(default="support@arbio.example", alias="EMAIL_FROM")
    email_reply_domain: str = Field(default="reply.arbio.example", alias="EMAIL_REPLY_DOMAIN")

    @property
    def resolved_database_path(self) -> Path:
        path = Path(self.database_path)
        return path if path.is_absolute() else (PROJECT_ROOT / path).resolve()

    @property
    def resolved_pack_path(self) -> Path:
        path = Path(self.arbio_pack_path)
        return path if path.is_absolute() else (PROJECT_ROOT / path).resolve()

    @property
    def effective_session_secret(self) -> str:
        return self.session_resume_secret or self.session_secret

    @property
    def secure_cookies(self) -> bool:
        return self.app_origin.lower().startswith("https://")

    @property
    def media_wss_base_url(self) -> str:
        parsed = urlparse(self.public_webhook_base_url)
        scheme = "wss" if parsed.scheme in ("https", "wss") else "ws"
        return f"{scheme}://{parsed.netloc}{parsed.path.rstrip('/')}"
