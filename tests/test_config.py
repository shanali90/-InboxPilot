from pathlib import Path

import pytest
from pydantic import ValidationError

from app.config import Settings


def _values() -> dict[str, str]:
    return {
        "GEMINI_API_KEY": "test-key",
        "GEMINI_MODEL": "gemini-test",
        "DATABASE_URL": "sqlite:///./test.db",
        "OWNER_WHATSAPP_NUMBER": "+123456789",
        "WHATSAPP_TOKEN": "token",
        "WHATSAPP_PHONE_NUMBER_ID": "phone-id",
        "WHATSAPP_VERIFY_TOKEN": "verify",
        "WHATSAPP_APP_SECRET": "app-secret",
        "CRON_SECRET": "cron-secret",
        "FERNET_KEY": "fernet-key",
        "GMAIL_CREDENTIALS_PATH": "credentials.json",
    }


def test_settings_load_and_validate_environment_values() -> None:
    settings = Settings(_env_file=None, **_values())

    assert settings.gemini_model == "gemini-test"
    assert settings.database_url == "sqlite:///./test.db"
    assert settings.gmail_credentials_path == Path("credentials.json")
    assert settings.dry_run is True
    assert settings.max_sends_per_day == 10


def test_settings_load_optional_encrypted_gmail_token() -> None:
    settings = Settings(
        _env_file=None,
        **_values(),
        GMAIL_ENCRYPTED_TOKEN="encrypted-token",
    )

    assert settings.gmail_encrypted_token is not None
    assert settings.gmail_encrypted_token.get_secret_value() == "encrypted-token"


def test_settings_load_optional_gmail_client_secrets_json() -> None:
    settings = Settings(
        _env_file=None,
        **_values(),
        GMAIL_CLIENT_SECRETS_JSON='{"installed": {}}',
    )

    assert settings.gmail_client_secrets_json is not None
    assert settings.gmail_client_secrets_json.get_secret_value() == '{"installed": {}}'


def test_settings_reject_invalid_database_url() -> None:
    values = _values()
    values["DATABASE_URL"] = "not-a-url"

    with pytest.raises(ValidationError):
        Settings(_env_file=None, **values)
