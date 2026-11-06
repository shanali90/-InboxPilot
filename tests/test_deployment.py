from pathlib import Path

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.config import Settings
from app.db import Base
from app.gmail_auth import _client_config, _fernet, load_gmail_credentials
from app.models import AppState
from app.poll import _record_poll_failure
from app.main import cron_ping
from app.main import cron_status
from scripts import push_token_to_db


def values(**overrides: str) -> dict[str, str]:
    result = {
        "GEMINI_API_KEY": "key",
        "GEMINI_MODEL": "model",
        "DATABASE_URL": "sqlite://",
        "OWNER_WHATSAPP_NUMBER": "+123456789",
        "WHATSAPP_TOKEN": "token",
        "WHATSAPP_PHONE_NUMBER_ID": "phone",
        "WHATSAPP_VERIFY_TOKEN": "verify",
        "WHATSAPP_APP_SECRET": "secret",
        "CRON_SECRET": "cron",
        "FERNET_KEY": "x" * 43 + "=",
    }
    result.update(overrides)
    return result


def test_postgres_url_normalizes_to_psycopg() -> None:
    settings = Settings(_env_file=None, **values(DATABASE_URL="postgresql://user:pass@host/db"))
    assert settings.database_url == "postgresql+psycopg://user:pass@host/db"


def test_real_send_requires_explicit_allow() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **values(DRY_RUN="false"))
    settings = Settings(_env_file=None, **values(DRY_RUN="false", ALLOW_REAL_SEND="true"))
    assert settings.allow_real_send


def test_gmail_token_loads_from_database(monkeypatch, tmp_path: Path) -> None:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    settings = Settings(_env_file=None, **values(
        DATABASE_URL="sqlite://", GMAIL_CREDENTIALS_JSON='{"installed":{"token_uri":"https://oauth","client_id":"id","client_secret":"secret"}}'
    ))
    encrypted = _fernet(settings).encrypt(b"refresh-token")
    with factory() as db:
        db.add(AppState(key="gmail_refresh_token", value=encrypted.decode()))
        db.commit()
    monkeypatch.setattr("app.gmail_auth.SessionLocal", factory, raising=False)
    monkeypatch.setattr("app.gmail_auth.ensure_schema", lambda: None, raising=False)
    monkeypatch.setattr("app.db.SessionLocal", factory)
    credentials = load_gmail_credentials(settings, tmp_path / "missing.bin")
    assert credentials.refresh_token == "refresh-token"


def test_gmail_token_loads_from_environment_when_database_and_file_are_missing(
    monkeypatch, tmp_path: Path
) -> None:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    settings = Settings(
        _env_file=None,
        **values(
            DATABASE_URL="sqlite://",
            GMAIL_CREDENTIALS_JSON='{"installed":{"token_uri":"https://oauth","client_id":"id","client_secret":"secret"}}',
            GMAIL_ENCRYPTED_TOKEN=_fernet(
                Settings(_env_file=None, **values())
            ).encrypt(b"environment-refresh-token").decode(),
        ),
    )
    monkeypatch.setattr("app.db.SessionLocal", factory)
    monkeypatch.setattr("app.db.ensure_schema", lambda: None)
    credentials = load_gmail_credentials(settings, tmp_path / "missing.bin")
    assert credentials.refresh_token == "environment-refresh-token"


def test_gmail_client_secrets_load_from_environment_when_file_is_missing(
    tmp_path: Path,
) -> None:
    settings = Settings(
        _env_file=None,
        **values(
            GMAIL_CREDENTIALS_PATH=str(tmp_path / "missing-credentials.json"),
            GMAIL_CLIENT_SECRETS_JSON=(
                '{"installed":{"token_uri":"https://oauth",'
                '"client_id":"id","client_secret":"secret"}}'
            )
        ),
    )

    assert _client_config(settings)["installed"]["client_id"] == "id"


def test_poll_failure_alert_is_sent_once(monkeypatch) -> None:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    calls: list[dict] = []

    async def record(db, recipient, payload, settings):
        calls.append(payload)

    monkeypatch.setattr("app.poll.queue_notification", record)
    with factory() as db:
        db.add(AppState(key="poll_failures", value="2"))
        db.commit()
        import asyncio

        asyncio.run(_record_poll_failure(db, Settings(_env_file=None, **values())))
        db.commit()
        asyncio.run(_record_poll_failure(db, Settings(_env_file=None, **values())))
        assert len(calls) == 1


def test_cron_ping_rejects_missing_secret() -> None:
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as error:
        cron_ping(None, Settings(_env_file=None, **values()))
    assert error.value.status_code == 403


def test_cron_status_rejects_missing_secret() -> None:
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as error:
        cron_status(None, Settings(_env_file=None, **values()))
    assert error.value.status_code == 403


def test_push_token_reports_success_and_readback(monkeypatch, capsys, tmp_path: Path) -> None:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    settings = Settings(_env_file=None, **values())
    token_path = tmp_path / "token.bin"
    token_path.write_bytes(_fernet(settings).encrypt(b"refresh-token"))
    monkeypatch.setattr(push_token_to_db, "get_settings", lambda: settings)
    monkeypatch.setattr(push_token_to_db, "SessionLocal", factory)
    monkeypatch.setattr(push_token_to_db, "ensure_schema", lambda: None)

    assert push_token_to_db.main(token_path) == 0
    output = capsys.readouterr().out
    assert "Token stored successfully" in output
    assert "Read-back OK" in output
    assert "refresh-token" not in output


def test_push_token_reports_missing_local_token(monkeypatch, capsys, tmp_path: Path) -> None:
    settings = Settings(_env_file=None, **values())
    monkeypatch.setattr(push_token_to_db, "get_settings", lambda: settings)

    assert push_token_to_db.main(tmp_path / "missing.bin") == 1
    assert "Error: no local token found" in capsys.readouterr().out
