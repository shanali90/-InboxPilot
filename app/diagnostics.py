from __future__ import annotations

from collections.abc import Callable
import json
from typing import Any

from sqlalchemy import inspect, text

from app.gmail_auth import _client_config, _fernet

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


def deployment_status(
    settings: Any,
    database_engine: Any,
    session_factory: Callable[[], Any],
    *,
    allow_file_credentials: bool = True,
) -> dict[str, bool]:
    result = {
        key: False
        for key in STATUS_KEYS
    }
    result.update(
        whatsapp_mode=settings.whatsapp_mode == "live",
        dry_run=settings.dry_run,
        owner_number_configured=bool(settings.owner_whatsapp_number.strip()),
        whatsapp_token_present=bool(settings.whatsapp_token.get_secret_value().strip()),
        app_secret_present=bool(settings.whatsapp_app_secret.get_secret_value().strip()),
        verify_token_present=bool(settings.whatsapp_verify_token.get_secret_value().strip()),
    )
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
