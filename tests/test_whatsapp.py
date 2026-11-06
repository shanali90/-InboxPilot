import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.config import Settings
from app.db import Base
from app.models import AppState, ProcessedEvent
from app.whatsapp.client import WhatsAppClient, simulated_messages
from app.whatsapp.webhook import (
    _is_owner,
    extract_events,
    window_expires_in,
    window_open,
)


def settings() -> Settings:
    return Settings(
        _env_file=None,
        GEMINI_API_KEY="key",
        GEMINI_MODEL="model",
        DATABASE_URL="sqlite://",
        OWNER_WHATSAPP_NUMBER="+1 (234) 567-890",
        WHATSAPP_TOKEN="token",
        WHATSAPP_PHONE_NUMBER_ID="phone",
        WHATSAPP_VERIFY_TOKEN="verify",
        WHATSAPP_APP_SECRET="secret",
        CRON_SECRET="cron",
        FERNET_KEY="fernet",
        GMAIL_CREDENTIALS_PATH="credentials.json",
    )


def test_extracts_supported_replies_and_ignores_statuses() -> None:
    events = extract_events(
        {
            "entry": [
                {
                    "changes": [
                        {
                            "value": {
                                "statuses": [{"id": "status"}],
                                "messages": [
                                    {"id": "t", "from": "123", "type": "text", "text": {"body": "hi"}},
                                    {
                                        "id": "l",
                                        "from": "123",
                                        "type": "interactive",
                                        "interactive": {"type": "list_reply", "list_reply": {"id": "row"}},
                                    },
                                ],
                            }
                        }
                    ]
                }
            ]
        }
    )
    assert [(event.message_id, event.value) for event in events] == [("t", "hi"), ("l", "row")]


@pytest.mark.parametrize(
    ("sender", "owner"),
    [
        ("+92 300-1234567", "03001234567"),
        ("03001234567", "+923001234567"),
        ("+1 (234) 567-890", "1234567890"),
    ],
)
def test_owner_number_normalization(sender: str, owner: str) -> None:
    assert _is_owner(sender, owner)


def test_owner_number_normalization_rejects_other_numbers() -> None:
    assert not _is_owner("+923001234567", "03001234568")


def test_live_check_builds_meta_signature() -> None:
    from scripts.check_live import build_signature

    assert build_signature("app-secret", b'{"ok":true}') == (
        "sha256=322bc77012ced85996cf73b01ca29037406e06779925f7b8de123f64fdd16add"
    )


def test_live_check_secret_input_reports_source_without_value(monkeypatch, capsys) -> None:
    from scripts.check_live import _read_secret

    monkeypatch.setenv("CRON_SECRET", "  'secret-value'\r\n")
    value, source = _read_secret("CRON_SECRET", "unused")
    assert value == "secret-value"
    assert source == "environment"
    output = capsys.readouterr().out
    assert "length=12" in output
    assert "secret-value" not in output


def test_recent_event_rejects_sensitive_shaped_values() -> None:
    from app.diagnostics import record_recent_event, recent_events

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        record_recent_event(
            "+923001234567",
            "token-value",
            db=db,
            exception_class="secret-token-value",
        )
        db.commit()
        event = recent_events(db)[-1]
    serialized = json.dumps(event)
    assert "923001234567" not in serialized
    assert "token-value" not in serialized
    assert "secret-token-value" not in serialized


def test_live_check_advises_for_failed_mode_and_boolean() -> None:
    from scripts.check_live import _what_to_fix

    payload = {
        "whatsapp_mode_value": "other",
        "database_reachable": False,
        "recent_events": [],
        "app_started_at": "2026-01-02T00:00:00+00:00",
        "config_loaded_at": "2026-01-03T00:00:00+00:00",
    }

    import io
    from contextlib import redirect_stdout

    output = io.StringIO()
    with redirect_stdout(output):
        _what_to_fix(payload)
    text = output.getvalue()
    assert "stray whitespace" in text
    assert "DATABASE_URL" in text
    assert "redeploy" in text


@pytest.mark.parametrize(
    ("status_code", "advice"),
    [
        (401, "CRON_SECRET does not match Render"),
        (403, "CRON_SECRET does not match Render"),
        (404, "this endpoint is not deployed yet"),
        (429, "wait a minute"),
        (500, "server error or still starting"),
        (502, "server error or still starting"),
        (503, "server error or still starting"),
        (504, "server error or still starting"),
    ],
)
def test_live_check_http_status_advice(status_code: int, advice: str) -> None:
    from scripts.check_live import _http_error_advice

    assert advice in _http_error_advice(status_code)


def test_live_check_http_error_prints_only_path_and_status() -> None:
    from scripts.check_live import (
        LiveCheckHTTPError,
        _print_http_error,
        _raise_for_status,
    )

    import io
    from contextlib import redirect_stdout

    output = io.StringIO()
    with redirect_stdout(output):
        _print_http_error(LiveCheckHTTPError("/cron/status", 403))
    text = output.getvalue()
    assert "/cron/status" in text
    assert "403" in text
    assert "response-body" not in text
    assert "Authorization" not in text


@pytest.mark.parametrize("status_code", [401, 403, 404, 429, 500, 502, 503, 504])
def test_live_check_fake_http_response_keeps_only_status(status_code: int) -> None:
    from scripts.check_live import LiveCheckHTTPError, _raise_for_status

    class FakeResponse:
        def __init__(self, status: int) -> None:
            self.status_code = status

    with pytest.raises(LiveCheckHTTPError) as error:
        _raise_for_status(FakeResponse(status_code), "/cron/status")
    assert error.value.endpoint_path == "/cron/status"
    assert error.value.status_code == status_code


@pytest.mark.asyncio
async def test_meta_limits_are_enforced() -> None:
    client = WhatsAppClient(settings())
    with pytest.raises(ValueError, match="4096"):
        await client.send_text("123", "x" * 4097)
    await client.send_list("123", "body", "open", [{"id": str(i), "title": "x"} for i in range(11)])
    await client.send_buttons("123", "body", [{"id": str(i), "title": "x"} for i in range(4)])


@pytest.mark.asyncio
async def test_interactive_payloads_are_safely_truncated() -> None:
    simulated_messages.clear()
    client = WhatsAppClient(settings())
    await client.send_list(
        "123",
        "b" * 1500,
        "button" * 10,
        [{"id": "i" * 250, "title": "t" * 40, "description": "d" * 100}],
    )
    payload = simulated_messages[-1].payload["interactive"]
    assert len(payload["body"]["text"]) == 1024
    assert len(payload["action"]["button"]) == 20
    assert len(payload["action"]["sections"][0]["title"]) <= 24
    row = payload["action"]["sections"][0]["rows"][0]
    assert len(row["id"]) == 200
    assert len(row["title"]) == 24
    assert row["title"].endswith("...")
    assert len(row["description"]) == 72

    await client.send_buttons("123", "body", [{"id": str(i), "title": "x" * 30} for i in range(5)])
    buttons = simulated_messages[-1].payload["interactive"]["action"]["buttons"]
    assert len(buttons) == 3
    assert all(len(item["reply"]["title"]) == 20 for item in buttons)


def test_window_open_and_expiry() -> None:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(
            AppState(
                key="last_user_message_at",
                value=(datetime.now(timezone.utc) - timedelta(hours=23)).isoformat(),
            )
        )
        db.commit()
        assert window_open(db)
        assert window_expires_in(db) > timedelta(0)
        db.get(AppState, "last_user_message_at").value = (
            datetime.now(timezone.utc) - timedelta(hours=25)
        ).isoformat()
        assert not window_open(db)


def test_signature_and_verification() -> None:
    from app.main import app
    from app.whatsapp.webhook import get_settings

    app.dependency_overrides[get_settings] = settings
    try:
        client = TestClient(app)
        response = client.get(
            "/webhook/whatsapp",
            params={
                "hub.mode": "subscribe",
                "hub.verify_token": "verify",
                "hub.challenge": "12345",
            },
        )
        assert response.status_code == 200
        assert response.text == "12345"
        assert response.headers["content-type"] == "text/plain; charset=utf-8"

        response = client.get(
            "/webhook/whatsapp",
            params={
                "hub.mode": "subscribe",
                "hub.verify_token": "wrong",
                "hub.challenge": "12345",
            },
        )
        assert response.status_code == 403

        body = json.dumps({"entry": []}).encode()
        signature = hmac.new(b"secret", body, hashlib.sha256).hexdigest()
        response = client.post(
            "/webhook/whatsapp",
            content=body,
            headers={"X-Hub-Signature-256": f"sha256={signature}"},
        )
        assert response.status_code == 200
    finally:
        app.dependency_overrides.clear()
