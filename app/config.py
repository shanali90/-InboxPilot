from functools import lru_cache
from pathlib import Path
from datetime import datetime, timezone

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

CONFIG_LOADED_AT = datetime.now(timezone.utc)

class Settings(BaseSettings):
    """Application configuration loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    gemini_api_key: SecretStr = Field(validation_alias="GEMINI_API_KEY")
    gemini_model: str = Field(validation_alias="GEMINI_MODEL", min_length=1)
    gemini_fallback_models: str = Field(
        default="", validation_alias="GEMINI_FALLBACK_MODELS"
    )
    database_url: str = Field(validation_alias="DATABASE_URL", min_length=1)
    owner_whatsapp_number: str = Field(
        validation_alias="OWNER_WHATSAPP_NUMBER", min_length=1
    )
    whatsapp_token: SecretStr = Field(validation_alias="WHATSAPP_TOKEN", min_length=1)
    whatsapp_phone_number_id: str = Field(
        validation_alias="WHATSAPP_PHONE_NUMBER_ID", min_length=1
    )
    whatsapp_verify_token: SecretStr = Field(
        validation_alias="WHATSAPP_VERIFY_TOKEN", min_length=1
    )
    whatsapp_app_secret: SecretStr = Field(
        validation_alias="WHATSAPP_APP_SECRET", min_length=1
    )
    cron_secret: SecretStr = Field(validation_alias="CRON_SECRET", min_length=1)
    fernet_key: SecretStr = Field(validation_alias="FERNET_KEY", min_length=1)
    gmail_credentials_path: Path = Field(
        default=Path("credentials.json"), validation_alias="GMAIL_CREDENTIALS_PATH"
    )
    gmail_credentials_json: SecretStr | None = Field(
        default=None, validation_alias="GMAIL_CREDENTIALS_JSON"
    )
    gmail_client_secrets_json: SecretStr | None = Field(
        default=None, validation_alias="GMAIL_CLIENT_SECRETS_JSON"
    )
    gmail_encrypted_token: SecretStr | None = Field(
        default=None, validation_alias="GMAIL_ENCRYPTED_TOKEN"
    )
    dry_run: bool = Field(default=True, validation_alias="DRY_RUN")
    max_sends_per_day: int = Field(
        default=10, validation_alias="MAX_SENDS_PER_DAY", gt=0
    )
    gemini_requests_per_minute: int = Field(
        default=10, validation_alias="GEMINI_REQUESTS_PER_MINUTE", gt=0
    )
    gemini_max_text_length: int = Field(
        default=12_000, validation_alias="GEMINI_MAX_TEXT_LENGTH", gt=0
    )
    gemini_timeout_seconds: float = Field(
        default=30, validation_alias="GEMINI_TIMEOUT_SECONDS", gt=0
    )
    whatsapp_api_version: str = Field(
        default="v27.0", validation_alias="WHATSAPP_API_VERSION", min_length=1
    )
    whatsapp_mode: str = Field(
        default="simulate", validation_alias="WHATSAPP_MODE"
    )
    whatsapp_template_name: str = Field(
        default="inboxpilot_notification", validation_alias="WHATSAPP_TEMPLATE_NAME"
    )
    whatsapp_template_lang: str = Field(
        default="en_US", validation_alias="WHATSAPP_TEMPLATE_LANG"
    )
    allow_real_send: bool = Field(default=False, validation_alias="ALLOW_REAL_SEND")
    cors_allowed_origins: str = Field(
        default="", validation_alias="CORS_ALLOWED_ORIGINS"
    )

    @field_validator(
        "gemini_api_key",
        "whatsapp_token",
        "whatsapp_verify_token",
        "whatsapp_app_secret",
        "cron_secret",
        "fernet_key",
        mode="before",
    )
    @classmethod
    def validate_secret_is_non_empty(cls, value: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("secret must not be empty")
        return value

    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, value: str) -> str:
        if "://" not in value:
            raise ValueError("DATABASE_URL must be a SQLAlchemy database URL")
        if value.startswith("postgresql://"):
            return "postgresql+psycopg://" + value.removeprefix("postgresql://")
        return value

    @field_validator("gemini_model")
    @classmethod
    def validate_gemini_model(cls, value: str) -> str:
        return value.strip()

    @field_validator("whatsapp_mode")
    @classmethod
    def validate_whatsapp_mode(cls, value: str) -> str:
        value = value.strip().lower()
        if value not in {"simulate", "live"}:
            raise ValueError("WHATSAPP_MODE must be simulate or live")
        return value

    @field_validator("cors_allowed_origins")
    @classmethod
    def validate_cors_allowed_origins(cls, value: str) -> str:
        origins = [origin.strip() for origin in value.split(",") if origin.strip()]
        if "*" in origins:
            raise ValueError("CORS_ALLOWED_ORIGINS must not contain '*'")
        for origin in origins:
            if not origin.startswith(("http://", "https://")):
                raise ValueError("CORS_ALLOWED_ORIGINS entries must be HTTP(S) origins")
        return ",".join(origins)

    @model_validator(mode="after")
    def validate_real_send_gate(self) -> "Settings":
        if not self.dry_run and not self.allow_real_send:
            raise ValueError("DRY_RUN=false requires ALLOW_REAL_SEND=true")
        return self


@lru_cache
def get_settings() -> Settings:
    """Return the cached application settings."""

    return Settings()
