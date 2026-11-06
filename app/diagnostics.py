from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone
import json
import re
from typing import Any

from sqlalchemy import inspect, text
from sqlalchemy.orm import Session

from app.gmail_auth import _client_config, _fernet
from app.config import CONFIG_LOADED_AT

STATUS_KEYS = (
    "database_reachable",
    "tables_present",
    "gmail_credentials_json_present_and_valid",
    "gmail_token_present_in_db",
    "gmail_token_decryptable_with_current_fernet_key",
    "whatsapp_mode",
    "dry_run",
    "owner_number_configured",
    "whatsapp_token_present",
    "app_secret_present",
    "verify_token_present",
)
REQUIRED_TABLES = {
    "app_state",
    "categories",
    "conversation_states",
    "drafts",
    "emails",
    "outbox",
    "processed_events",
}
RECENT_EVENTS_KEY = "recent_events"
MAX_RECENT_EVENTS = 30
_requests_received = 0


def increment_requests_received() -> int:
    global _requests_received
    _requests_received += 1
    return _requests_received


def requests_received() -> int:
    return _requests_received


def whatsapp_mode_value(settings: Any) -> str:
    raw = getattr(settings, "whatsapp_mode", None)
    if not isinstance(raw, str):
        return "unset"
    normalized = raw.strip().lower()
    if normalized == "live":
        return "live"
    if normalized == "simulate":
        return "simulate"
    return "other" if normalized else "unset"


def record_recent_event(
    event_type: str,
    reason_code: str,
    *,
    db: Session | None = None,
    status_code: int | None = None,
    meta_error_code: int | None = None,
    stage: str | None = None,
    exception_class: str | None = None,
) -> None:
    safe_event_type = (
        event_type
        if isinstance(event_type, str) and re.fullmatch(r"[a-z0-9_]{1,32}", event_type)
        else "unknown"
    )
    event: dict[str, Any] = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "event_type": safe_event_type,
        "reason_code": reason_code
        if isinstance(reason_code, str) and re.fullmatch(r"[a-z0-9_]{1,64}", reason_code)
        else "unknown",
    }
    if event["reason_code"] == "reply_failed" or safe_event_type == "selftest":
        if isinstance(status_code, int):
            event["status_code"] = status_code
        if isinstance(meta_error_code, int):
            event["meta_error_code"] = meta_error_code
    if stage is not None and isinstance(stage, str) and re.fullmatch(r"[a-z0-9_]{1,64}", stage):
        event["stage"] = stage
    if exception_class is not None:
        value = exception_class if isinstance(exception_class, str) else type(exception_class).__name__
        event["exception_class"] = (
            value if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", value) else "Exception"
        )
    if safe_event_type == "poll" and isinstance(status_code, int):
        event["status_code"] = status_code

    owns_session = db is None
    if owns_session:
        from app.db import SessionLocal

        db = SessionLocal()
    try:
        state = db.get(_app_state_model(), RECENT_EVENTS_KEY)
        try:
            events = json.loads(state.value) if state is not None else []
        except json.JSONDecodeError:
            events = []
        if not isinstance(events, list):
            events = []
        events.append(event)
        events = events[-MAX_RECENT_EVENTS:]
        value = json.dumps(events, separators=(",", ":"))
        if state is None:
            db.add(_app_state_model()(key=RECENT_EVENTS_KEY, value=value))
        else:
            state.value = value
        if owns_session:
            db.commit()
    finally:
        if owns_session:
            db.close()


def recent_events(db: Session) -> list[dict[str, Any]]:
    state = db.get(_app_state_model(), RECENT_EVENTS_KEY)
    if state is None:
        return []
    try:
        events = json.loads(state.value)
    except json.JSONDecodeError:
        return []
    return events[-MAX_RECENT_EVENTS:] if isinstance(events, list) else []


def _app_state_model():
    from app.models import AppState

    return AppState


def deployment_status(
    settings: Any,
    database_engine: Any,
    session_factory: Callable[[], Any],
    *,
    allow_file_credentials: bool = True,
    app_started_at: datetime | None = None,
) -> dict[str, bool | str]:
    result = {
        key: False
        for key in STATUS_KEYS
    }
    result.update(
        whatsapp_mode=whatsapp_mode_value(settings) == "live",
        whatsapp_mode_value=whatsapp_mode_value(settings),
        dry_run=settings.dry_run,
        owner_number_configured=bool(settings.owner_whatsapp_number.strip()),
        whatsapp_token_present=bool(settings.whatsapp_token.get_secret_value().strip()),
        app_secret_present=bool(settings.whatsapp_app_secret.get_secret_value().strip()),
        verify_token_present=bool(settings.whatsapp_verify_token.get_secret_value().strip()),
    )
    result["config_loaded_at"] = CONFIG_LOADED_AT.isoformat()
    result["app_started_at"] = (app_started_at or CONFIG_LOADED_AT).isoformat()
    try:
        with database_engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        result["database_reachable"] = True
        result["tables_present"] = REQUIRED_TABLES.issubset(
            set(inspect(database_engine).get_table_names())
        )
    except Exception:
        return result

    try:
        if allow_file_credentials:
            _client_config(settings)
        else:
            raw = (
                settings.gmail_credentials_json.get_secret_value()
                if settings.gmail_credentials_json is not None
                else settings.gmail_client_secrets_json.get_secret_value()
                if settings.gmail_client_secrets_json is not None
                else None
            )
            if raw is None:
                raise ValueError("Gmail client secrets environment variable is missing")
            client_config = json.loads(raw)
            installed = client_config["installed"]
            for key in ("token_uri", "client_id", "client_secret"):
                if not installed.get(key):
                    raise ValueError("Gmail client secrets are incomplete")
        result["gmail_credentials_json_present_and_valid"] = True
    except Exception:
        pass

    try:
        with session_factory() as session:
            row = session.execute(
                text("SELECT value FROM app_state WHERE key = :key"),
                {"key": "gmail_refresh_token"},
            ).first()
            result["gmail_token_present_in_db"] = row is not None
            if row is not None:
                try:
                    _fernet(settings).decrypt(row[0].encode()).decode()
                    result["gmail_token_decryptable_with_current_fernet_key"] = True
                except Exception:
                    pass
    except Exception:
        pass
    return result
