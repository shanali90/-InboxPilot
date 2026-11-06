from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db import SessionLocal, ensure_schema, get_db
from app.diagnostics import increment_requests_received, record_recent_event
from app.models import AppState, Outbox, ProcessedEvent
from app.whatsapp.client import WhatsAppClient

router = APIRouter()
logger = logging.getLogger(__name__)
MAX_BODY_SIZE = 256 * 1024
MAX_MESSAGE_SIZE = 4096
WEBHOOK_RATE_LIMIT = 60
WEBHOOK_RATE_WINDOW_SECONDS = 60.0
WINDOW = timedelta(hours=24)
_rate_limit_lock = threading.Lock()
_rate_limit_windows: dict[str, list[float]] = {}


@dataclass(frozen=True)
class IncomingEvent:
    message_id: str
    sender: str
    kind: str
    value: str


@router.get("/webhook/whatsapp")
async def verify_webhook(
    mode: str | None = Query(default=None, alias="hub.mode"),
    verify_token: str | None = Query(default=None, alias="hub.verify_token"),
    challenge: str | None = Query(default=None, alias="hub.challenge"),
    settings: Settings = Depends(get_settings),
) -> PlainTextResponse:
    if mode is None or verify_token is None or challenge is None:
        logger.info("whatsapp_verification reason_code=missing_params")
        _record_webhook_event("verify_failed")
        raise HTTPException(status_code=403, detail="invalid verification request")
    if mode != "subscribe":
        logger.info("whatsapp_verification reason_code=wrong_mode")
        _record_webhook_event("verify_failed")
        raise HTTPException(status_code=403, detail="invalid verification mode")
    expected = settings.whatsapp_verify_token.get_secret_value().strip()
    if not hmac.compare_digest(verify_token, expected):
        logger.info("whatsapp_verification reason_code=token_mismatch")
        _record_webhook_event("verify_failed")
        raise HTTPException(status_code=403, detail="invalid verification token")
    logger.info("whatsapp_verification reason_code=ok")
    _record_webhook_event("verify_ok")
    return PlainTextResponse(challenge, status_code=200)


@router.post("/webhook/whatsapp")
async def receive_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    settings: Settings = Depends(get_settings),
) -> dict[str, str]:
    increment_requests_received()
    body = await request.body()
    if len(body) > MAX_BODY_SIZE:
        _record_webhook_event("bad_json")
        raise HTTPException(status_code=413, detail="request body too large")
    signature = request.headers.get("x-hub-signature-256", "")
    if not signature:
        logger.info("whatsapp reason_code=signature_missing")
        _record_webhook_event("signature_missing")
        raise HTTPException(status_code=403, detail="invalid signature")
    expected = "sha256=" + hmac.new(
        settings.whatsapp_app_secret.get_secret_value().encode(), body, hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(signature, expected):
        logger.info("whatsapp reason_code=signature_invalid")
        _record_webhook_event("signature_invalid")
        raise HTTPException(status_code=403, detail="invalid signature")
    client_host = request.client.host if request.client else "unknown"
    if not _allow_webhook_request(client_host):
        logger.info("whatsapp reason_code=rate_limited")
        _record_webhook_event("rate_limited")
        raise HTTPException(status_code=429, detail="webhook rate limited")
    try:
        payload = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        logger.info("whatsapp reason_code=bad_json")
        _record_webhook_event("bad_json")
        raise HTTPException(status_code=400, detail="malformed JSON") from None
    if not isinstance(payload, dict):
        logger.info("whatsapp reason_code=bad_json")
        _record_webhook_event("bad_json")
        raise HTTPException(status_code=400, detail="malformed payload")
    logger.info("whatsapp reason_code=parsed_ok")
    _record_webhook_event("parsed_ok")
    background_tasks.add_task(process_payload, payload, settings)
    return {"status": "ok"}


async def process_payload(payload: dict[str, Any], settings: Settings | None = None) -> None:
    settings = settings or get_settings()
    try:
        ensure_schema()
        with SessionLocal() as db:
            events = extract_events(payload)
            if not events:
                reason = (
                    "status_update_ignored"
                    if any(
                        isinstance(change, dict)
                        and isinstance(change.get("value"), dict)
                        and change["value"].get("statuses")
                        for entry in payload.get("entry", [])
                        if isinstance(entry, dict)
                        for change in entry.get("changes", [])
                    )
                    else "unsupported_type"
                )
                logger.info("whatsapp reason_code=%s", reason)
                record_recent_event("webhook", reason, db=db)
                db.commit()
            for event in events:
                if not _is_owner(event.sender, settings.owner_whatsapp_number):
                    logger.info("whatsapp reason_code=not_owner")
                    record_recent_event("webhook", "not_owner", db=db)
                    db.commit()
                    continue
                if not _claim_event(db, event.message_id):
                    logger.info("whatsapp reason_code=duplicate")
                    record_recent_event("webhook", "duplicate", db=db)
                    db.commit()
                    continue
                _set_state(db, "last_user_message_at", datetime.now(timezone.utc).isoformat())
                db.flush()
                try:
                    from app.bot.router import BotRouter

                    await BotRouter(settings=settings).handle(event)
                    logger.info("whatsapp reason_code=reply_sent")
                    record_recent_event("webhook", "reply_sent", db=db)
                    db.commit()
                except Exception as error:
                    db.rollback()
                    status_code = getattr(error, "status_code", None)
                    meta_error_code = getattr(error, "error_code", None)
                    reason_code = _exception_reason(error)
                    record_recent_event(
                        "webhook",
                        reason_code,
                        db=db,
                        exception_class=type(error).__name__,
                    )
                    logger.warning(
                        "whatsapp reason_code=%s exception_class=%s",
                        reason_code,
                        type(error).__name__,
                    )
                    try:
                        await WhatsAppClient(settings).send_text(
                            event.sender,
                            f"InboxPilot is online. I had a problem loading your menu "
                            f"(code: {reason_code}).",
                        )
                    except Exception as fallback_error:
                        logger.warning(
                            "whatsapp reason_code=reply_failed exception_class=%s",
                            type(fallback_error).__name__,
                        )
                    logger.warning(
                        "whatsapp reason_code=reply_failed status_code=%s meta_error_code=%s",
                        status_code if status_code is not None else "unavailable",
                        meta_error_code if meta_error_code is not None else "unavailable",
                    )
                    record_recent_event(
                        "webhook",
                        "reply_failed",
                        status_code=status_code if isinstance(status_code, int) else None,
                        meta_error_code=meta_error_code if isinstance(meta_error_code, int) else None,
                    )
                    db.commit()
    except Exception as error:
        logger.error(
            '{"event":"whatsapp_processing_failed","error_type":"%s"}',
            type(error).__name__,
        )


def _exception_reason(error: Exception) -> str:
    if getattr(error, "error_code", None) == 131047:
        return "outside_window"
    if getattr(error, "status_code", None) in {401, 403}:
        return "whatsapp_auth_failed"
    if isinstance(error, (ConnectionError, TimeoutError)):
        return "whatsapp_unreachable"
    return "processing_failed"


def extract_events(payload: dict[str, Any]) -> list[IncomingEvent]:
    events: list[IncomingEvent] = []
    for entry in payload.get("entry", []):
        if not isinstance(entry, dict):
            continue
        for change in entry.get("changes", []):
            value = change.get("value", {}) if isinstance(change, dict) else {}
            for message in value.get("messages", []) if isinstance(value, dict) else []:
                if not isinstance(message, dict) or not message.get("id") or not message.get("from"):
                    logger.info("whatsapp reason_code=unsupported_type")
                    continue
                kind = message.get("type")
                if kind == "text" and isinstance(message.get("text"), dict):
                    text = message["text"].get("body")
                    if isinstance(text, str) and len(text) <= MAX_MESSAGE_SIZE:
                        events.append(IncomingEvent(message["id"], message["from"], "text", text))
                    else:
                        logger.info("whatsapp reason_code=message_too_large")
                elif kind == "interactive" and isinstance(message.get("interactive"), dict):
                    interactive = message["interactive"]
                    reply = interactive.get("list_reply") or interactive.get("button_reply")
                    if isinstance(reply, dict) and isinstance(reply.get("id"), str):
                        events.append(IncomingEvent(message["id"], message["from"], "interactive", reply["id"]))
                    else:
                        logger.info("whatsapp reason_code=unsupported_type")
                else:
                    logger.info("whatsapp reason_code=unsupported_type")
    return events


def window_open(db: Session) -> bool:
    value = _get_state(db, "last_user_message_at")
    if not value:
        return False
    try:
        timestamp = datetime.fromisoformat(value)
    except ValueError:
        return False
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - timestamp < WINDOW


def window_expires_in(db: Session) -> timedelta:
    value = _get_state(db, "last_user_message_at")
    if not value:
        return timedelta(0)
    try:
        timestamp = datetime.fromisoformat(value)
    except ValueError:
        return timedelta(0)
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    return max(timedelta(0), timestamp + WINDOW - datetime.now(timezone.utc))


def window_status(db: Session) -> str:
    remaining = window_expires_in(db)
    return "window open" if remaining > timedelta(0) else "window closed"


async def queue_notification(
    db: Session, recipient: str, payload: dict[str, Any], settings: Settings
) -> None:
    if window_open(db):
        await WhatsAppClient(settings)._send(recipient, payload)
        return
    db.add(Outbox(recipient=recipient, payload=json.dumps(payload, separators=(",", ":"))))
    last_template = _get_state(db, "last_template_sent_at")
    if not _recent(last_template):
        await WhatsAppClient(settings).send_template(recipient)
        _set_state(db, "last_template_sent_at", datetime.now(timezone.utc).isoformat())


async def _deliver_outbox(db: Session, recipient: str, settings: Settings) -> None:
    if not window_open(db):
        return
    rows = db.scalars(
        select(Outbox).where(Outbox.recipient == recipient, Outbox.delivered_at.is_(None)).order_by(Outbox.id)
    ).all()
    client = WhatsAppClient(settings)
    for row in rows:
        payload = json.loads(row.payload)
        await client._send(recipient, payload)
        row.delivered_at = datetime.now(timezone.utc)


def _claim_event(db: Session, event_id: str) -> bool:
    try:
        with db.begin_nested():
            db.add(ProcessedEvent(provider="whatsapp", event_id=event_id))
            db.flush()
        return True
    except IntegrityError:
        return False


def _set_state(db: Session, key: str, value: str) -> None:
    state = db.get(AppState, key)
    if state:
        state.value = value
    else:
        db.add(AppState(key=key, value=value))


def _get_state(db: Session, key: str) -> str | None:
    state = db.get(AppState, key)
    return state.value if state else None


def _recent(value: str | None) -> bool:
    if not value:
        return False
    try:
        timestamp = datetime.fromisoformat(value)
    except ValueError:
        return False
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - timestamp < WINDOW


def _allow_webhook_request(client_host: str) -> bool:
    now = time.monotonic()
    cutoff = now - WEBHOOK_RATE_WINDOW_SECONDS
    with _rate_limit_lock:
        timestamps = [timestamp for timestamp in _rate_limit_windows.get(client_host, []) if timestamp > cutoff]
        if len(timestamps) >= WEBHOOK_RATE_LIMIT:
            _rate_limit_windows[client_host] = timestamps
            return False
        timestamps.append(now)
        _rate_limit_windows[client_host] = timestamps
        return True


def _normalize_number(value: str) -> str:
    return re.sub(r"\D", "", value)


def _is_owner(sender: str, owner: str) -> bool:
    normalized_sender = _normalize_number(sender)
    normalized_owner = _normalize_number(owner)
    return bool(
        normalized_sender
        and normalized_owner
        and _pakistan_number(normalized_sender) == _pakistan_number(normalized_owner)
    )


def _pakistan_number(value: str) -> str:
    if value.startswith("0"):
        return "92" + value[1:]
    return value


def _sender_hash(sender: str, settings: Settings | None = None) -> str:
    settings = settings or get_settings()
    return hmac.new(
        settings.whatsapp_app_secret.get_secret_value().encode(),
        _normalize_number(sender).encode(),
        hashlib.sha256,
    ).hexdigest()[:16]


def _record_webhook_event(reason_code: str) -> None:
    try:
        record_recent_event("webhook", reason_code)
    except Exception:
        logger.warning("whatsapp_event_store_failed exception_class=database_error")
