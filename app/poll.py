from __future__ import annotations

import hmac
import json
import logging
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Callable

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import JSONResponse
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy import select

from app.categorizer import classify_email
from app.config import Settings, get_settings
from app.db import SessionLocal, ensure_schema
from app.diagnostics import record_recent_event
from app.gmail import GmailClient, ParsedMessage
from app.gmail_auth import (
    GmailCredentialsInvalidError,
    GmailCredentialsMissingError,
    GmailTokenDecryptError,
    GmailTokenMissingError,
    GmailTokenRevokedError,
)
from app.llm.gemini_client import GeminiFailure
from app.models import AppState, ConversationState, Email, ProcessedEvent
from app.whatsapp.client import WhatsAppClient
from app.whatsapp.webhook import window_expires_in, window_open, queue_notification

router = APIRouter()
logger = logging.getLogger(__name__)
_last_poll = 0.0
_gmail_factory: Callable[[Settings], GmailClient] | None = None
_gemini_factory = None
POLL_TIMEOUT_SECONDS = 25


class PollTimeoutError(TimeoutError):
    pass


def configure_poll_factories(gmail_factory, gemini_factory) -> None:
    global _gmail_factory, _gemini_factory
    _gmail_factory = gmail_factory
    _gemini_factory = gemini_factory


def _default_gmail(settings: Settings) -> GmailClient:
    from app.gmail_auth import load_gmail_credentials, refresh_credentials
    from googleapiclient.discovery import build

    credentials = refresh_credentials(load_gmail_credentials(settings))
    return GmailClient(build("gmail", "v1", credentials=credentials), dry_run=settings.dry_run)


def _default_gemini(settings: Settings):
    from app.llm.gemini_client import GeminiClient

    return GeminiClient(
        settings.gemini_api_key.get_secret_value(),
        settings.gemini_model,
        timeout_seconds=settings.gemini_timeout_seconds,
        requests_per_minute=settings.gemini_requests_per_minute,
        max_text_length=settings.gemini_max_text_length,
        fallback_models=[
            item.strip()
            for item in settings.gemini_fallback_models.split(",")
            if item.strip()
        ],
    )


def _state(db, key: str) -> str | None:
    item = db.get(AppState, key)
    return item.value if item else None


def _set_state(db, key: str, value: str) -> None:
    item = db.get(AppState, key)
    if item is None:
        db.add(AppState(key=key, value=value))
    else:
        item.value = value


def _from_parsed(message: ParsedMessage) -> Email:
    return Email(
        gmail_message_id=message.gmail_message_id,
        gmail_thread_id=message.thread_id,
        sender=message.sender,
        subject=message.subject,
        snippet=message.snippet,
        body=message.body or message.snippet,
        list_unsubscribe=message.list_unsubscribe,
        precedence=message.precedence,
        auto_submitted=message.auto_submitted,
    )


def _current_history_id(gmail: GmailClient, fallback: str) -> str:
    try:
        value = gmail.service.users().getProfile(userId="me").execute().get("historyId")
        return str(value) if value else fallback
    except Exception:
        return fallback


def _notification_payload(email: Email) -> dict:
    view_token = _action_token("view", email.id)
    reply_token = _action_token("reply", email.id)
    archive_token = _action_token("archive", email.id)
    body = f"{email.subject[:100]}\n{(email.summary or '')[:500]}"
    return {
        "type": "interactive",
        "interactive": {
            "type": "button",
            "body": {"text": body[:1024]},
            "action": {
                "buttons": [
                    {"type": "reply", "reply": {"id": view_token, "title": "View"}},
                    {"type": "reply", "reply": {"id": reply_token, "title": "Reply"}},
                    {"type": "reply", "reply": {"id": archive_token, "title": "Archive"}},
                ]
            },
        },
    }


def _action_token(action: str, target_id: int) -> str:
    return f"{action}:{target_id}:{secrets.token_urlsafe(6)}"


def _remember_view(db, owner: str, email: Email, payload: dict) -> None:
    key = "".join(character for character in owner if character.isdigit())
    state = db.scalar(select(ConversationState).where(ConversationState.owner == key))
    if state is None:
        state = ConversationState(owner=key)
        db.add(state)
        db.flush()
    try:
        rows = json.loads(state.row_tokens)
    except json.JSONDecodeError:
        rows = {}
    for button in payload.get("interactive", {}).get("action", {}).get("buttons", []):
        token = button.get("reply", {}).get("id", "")
        if token.startswith(("view:", "reply:", "archive:")):
            action = token.split(":", 1)[0]
            rows[token] = f"{email.id}:{action}"
    state.row_tokens = json.dumps(rows, separators=(",", ":"))


async def poll_once(settings: Settings | None = None) -> dict[str, int | str]:
    settings = settings or get_settings()
    deadline = time.monotonic() + POLL_TIMEOUT_SECONDS

    def check_deadline() -> None:
        if time.monotonic() >= deadline:
            raise PollTimeoutError("poll deadline exceeded")

    ensure_schema()
    check_deadline()
    gmail = (_gmail_factory or _default_gmail)(settings)
    gemini = (_gemini_factory or _default_gemini)(settings)
    processed = 0
    failed = 0
    with SessionLocal() as db:
        if _state(db, "paused") == "true":
            return {"status": "paused", "processed": 0, "failed": 0}
        history_id = _state(db, "gmail_history_id")
        try:
            messages = (
                gmail.fetch_history(history_id)
                if history_id
                else _fetch_initial_messages(gmail)
            )
        except Exception as error:
            await _record_poll_failure(db, settings, error, "fetch_history")
            db.commit()
            raise
        for parsed in messages:
            try:
                check_deadline()
            except Exception as error:
                await _record_poll_failure(db, settings, error, "fetch_history")
                db.commit()
                raise
            stage = "db_write"
            try:
                marker = db.scalar(
                    select(ProcessedEvent).where(
                        ProcessedEvent.provider == "gmail",
                        ProcessedEvent.event_id == parsed.gmail_message_id,
                    )
                )
                if marker:
                    continue
                email = db.scalar(select(Email).where(Email.gmail_message_id == parsed.gmail_message_id))
                if email is None:
                    email = _from_parsed(parsed)
                    db.add(email)
                    db.flush()
                stage = "gemini_call"
                classify_email(db, email, gemini)
                db.add(ProcessedEvent(provider="gmail", event_id=parsed.gmail_message_id))
                if email.action == "archive":
                    gmail.archive(email.gmail_message_id)
                    email.status = "archived"
                stage = "notify_whatsapp"
                client = WhatsAppClient(settings)
                payload = _notification_payload(email)
                _remember_view(db, settings.owner_whatsapp_number, email, payload)
                if window_open(db):
                    await client._send(settings.owner_whatsapp_number, payload)
                else:
                    await queue_notification(db, settings.owner_whatsapp_number, payload, settings)
                processed += 1
                db.commit()
            except Exception as error:
                db.rollback()
                await _record_poll_failure(db, settings, error, stage)
                db.commit()
                failed += 1
                continue
        _set_state(db, "gmail_history_id", _current_history_id(gmail, history_id or str(time.time_ns())))
        _set_state(db, "poll_failures", "0")
        _set_state(db, "poll_failure_alert_sent", "false")
        remaining = window_expires_in(db)
        if timedelta(0) < remaining <= timedelta(hours=2) and _state(db, "window_reminder_sent") != "true":
            await WhatsAppClient(settings).send_text(
                settings.owner_whatsapp_number,
                "Window ends soon, send me any message to keep me live",
            )
            _set_state(db, "window_reminder_sent", "true")
        if remaining <= timedelta(0):
            _set_state(db, "window_reminder_sent", "false")
        db.commit()
    return {"status": "ok", "processed": processed, "failed": failed}


def _fetch_initial_messages(gmail: GmailClient):
    try:
        return gmail.fetch_recent(limit=20, newer_than_days=2, unread_only=True)
    except TypeError:
        return gmail.fetch_recent()


async def _record_poll_failure(
    db, settings: Settings, error: Exception | None = None, stage: str = "unknown"
) -> None:
    failures = int(_state(db, "poll_failures") or "0") + 1
    _set_state(db, "poll_failures", str(failures))
    if error is not None:
        record_recent_event(
            "poll",
            _poll_reason(error),
            db=db,
            stage=stage,
            exception_class=type(error).__name__,
            status_code=_http_status(error),
        )
        logger.error(
            "poll_failed stage=%s exception_class=%s",
            stage,
            type(error).__name__,
        )
    if failures == 3 and _state(db, "poll_failure_alert_sent") != "true":
        payload = {
            "type": "text",
            "text": {"body": "InboxPilot poll failed three times; check the deployment logs."},
        }
        await queue_notification(db, settings.owner_whatsapp_number, payload, settings)
        _set_state(db, "poll_failure_alert_sent", "true")


@router.post("/cron/poll", response_model=None)
async def cron_poll(
    x_cron_secret: str | None = Header(default=None),
    settings: Settings = Depends(get_settings),
) -> dict[str, int | str] | JSONResponse:
    expected = settings.cron_secret.get_secret_value()
    if not x_cron_secret or not hmac.compare_digest(x_cron_secret, expected):
        raise HTTPException(status_code=403, detail="invalid cron secret")
    global _last_poll
    now = time.monotonic()
    if now - _last_poll < 30:
        raise HTTPException(status_code=429, detail="poll rate limited")
    _last_poll = now
    request_id = secrets.token_hex(8)
    try:
        result = await poll_once(settings)
        _record_poll_event("poll_ok")
        return result
    except Exception as error:
        reason_code = _poll_reason(error)
        status_code = {
            "db_unreachable": 503,
            "schema_missing": 500,
            "gmail_credentials_missing": 503,
            "gmail_credentials_invalid": 500,
            "gmail_token_missing": 503,
            "gmail_token_decrypt_failed": 500,
            "gmail_token_revoked": 401,
            "gemini_error": 502,
            "unknown": 500,
        }.get(reason_code, 500)
        logger.error(
            "poll_failed reason_code=%s exception_class=%s request_id=%s",
            reason_code,
            type(error).__name__,
            request_id,
        )
        _record_poll_event(reason_code)
        return JSONResponse(
            status_code=status_code,
            content={"status": "error", "reason_code": reason_code, "request_id": request_id},
        )


def _poll_reason(error: Exception) -> str:
    if isinstance(error, PollTimeoutError):
        return "poll_timeout"
    if isinstance(error, OperationalError):
        return "db_unreachable"
    if isinstance(error, SQLAlchemyError):
        return "schema_missing"
    if isinstance(error, GmailCredentialsMissingError):
        return "gmail_credentials_missing"
    if isinstance(error, GmailCredentialsInvalidError):
        return "gmail_credentials_invalid"
    if isinstance(error, GmailTokenMissingError):
        return "gmail_token_missing"
    if isinstance(error, GmailTokenDecryptError):
        return "gmail_token_decrypt_failed"
    if isinstance(error, GmailTokenRevokedError):
        return "gmail_token_revoked"
    if isinstance(error, GeminiFailure) or error.__class__.__module__.startswith("app.llm"):
        status = getattr(error.cause, "code", None) if isinstance(error, GeminiFailure) else None
        if status == 404:
            return "gemini_model_not_found"
        if status in {429, 503}:
            return "gemini_busy"
        return "gemini_error"
    return "unknown"


def _http_status(error: Exception) -> int | None:
    response = getattr(error, "resp", None)
    status = getattr(response, "status", None) or getattr(error, "status_code", None)
    return status if isinstance(status, int) else None


def _record_poll_event(reason_code: str) -> None:
    try:
        record_recent_event("poll", reason_code)
    except Exception:
        logger.warning("poll_event_store_failed exception_class=database_error")
