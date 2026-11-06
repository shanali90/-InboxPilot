from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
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
from app.models import AppState, Outbox, ProcessedEvent
from app.whatsapp.client import WhatsAppClient

router = APIRouter()
logger = logging.getLogger(__name__)
MAX_BODY_SIZE = 256 * 1024
WINDOW = timedelta(hours=24)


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
        raise HTTPException(status_code=403, detail="invalid verification request")
    if mode != "subscribe":
        logger.info("whatsapp_verification reason_code=wrong_mode")
        raise HTTPException(status_code=403, detail="invalid verification mode")
    expected = settings.whatsapp_verify_token.get_secret_value().strip()
    if not hmac.compare_digest(verify_token, expected):
        logger.info("whatsapp_verification reason_code=token_mismatch")
        raise HTTPException(status_code=403, detail="invalid verification token")
    logger.info("whatsapp_verification reason_code=ok")
    return PlainTextResponse(challenge, status_code=200)


@router.post("/webhook/whatsapp")
async def receive_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    settings: Settings = Depends(get_settings),
) -> dict[str, str]:
    body = await request.body()
    if len(body) > MAX_BODY_SIZE:
        raise HTTPException(status_code=413, detail="request body too large")
    signature = request.headers.get("x-hub-signature-256", "")
    expected = "sha256=" + hmac.new(
        settings.whatsapp_app_secret.get_secret_value().encode(), body, hashlib.sha256
    ).hexdigest()
    if not signature or not hmac.compare_digest(signature, expected):
        raise HTTPException(status_code=403, detail="invalid signature")
    try:
        payload = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise HTTPException(status_code=400, detail="malformed JSON") from None
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="malformed payload")
    background_tasks.add_task(process_payload, payload, settings)
    return {"status": "ok"}


async def process_payload(payload: dict[str, Any], settings: Settings | None = None) -> None:
    settings = settings or get_settings()
    try:
        ensure_schema()
        with SessionLocal() as db:
            events = extract_events(payload)
            if not events:
                logger.info('{"event":"whatsapp_message_ignored","reason":"no_supported_messages"}')
            for event in events:
                if not _is_owner(event.sender, settings.owner_whatsapp_number):
                    logger.info(
                        '{"event":"ignored_non_owner","sender_hash":"%s"}',
                        _sender_hash(event.sender, settings),
                    )
                    continue
                if not _claim_event(db, event.message_id):
                    logger.info('{"event":"whatsapp_message_ignored","reason":"duplicate_event"}')
                    continue
                _set_state(db, "last_user_message_at", datetime.now(timezone.utc).isoformat())
                db.flush()
                try:
                    await _deliver_outbox(db, event.sender, settings)
                    db.commit()
                    from app.bot.router import BotRouter

                    await BotRouter(settings=settings).handle(event)
                except Exception as error:
                    db.rollback()
                    logger.warning(
                        '{"event":"whatsapp_reply_failed","sender_hash":"%s","error_type":"%s"}',
                        _sender_hash(event.sender, settings),
                        type(error).__name__,
                    )
    except Exception as error:
        logger.error(
            '{"event":"whatsapp_processing_failed","error_type":"%s"}',
            type(error).__name__,
        )


def extract_events(payload: dict[str, Any]) -> list[IncomingEvent]:
    events: list[IncomingEvent] = []
    for entry in payload.get("entry", []):
        if not isinstance(entry, dict):
            continue
        for change in entry.get("changes", []):
            value = change.get("value", {}) if isinstance(change, dict) else {}
            for message in value.get("messages", []) if isinstance(value, dict) else []:
                if not isinstance(message, dict) or not message.get("id") or not message.get("from"):
                    logger.info('{"event":"whatsapp_message_ignored","reason":"malformed_message"}')
                    continue
                kind = message.get("type")
                if kind == "text" and isinstance(message.get("text"), dict):
                    text = message["text"].get("body")
                    if isinstance(text, str):
                        events.append(IncomingEvent(message["id"], message["from"], "text", text))
                    else:
                        logger.info('{"event":"whatsapp_message_ignored","reason":"invalid_text_message"}')
                elif kind == "interactive" and isinstance(message.get("interactive"), dict):
                    interactive = message["interactive"]
                    reply = interactive.get("list_reply") or interactive.get("button_reply")
                    if isinstance(reply, dict) and isinstance(reply.get("id"), str):
                        events.append(IncomingEvent(message["id"], message["from"], "interactive", reply["id"]))
                    else:
                        logger.info(
                            '{"event":"whatsapp_message_ignored","reason":"invalid_interactive_message"}'
                        )
                else:
                    logger.info('{"event":"whatsapp_message_ignored","reason":"unsupported_message_type"}')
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


def _normalize_number(value: str) -> str:
    return re.sub(r"\D", "", value)


def _is_owner(sender: str, owner: str) -> bool:
    normalized_sender = _normalize_number(sender)
    normalized_owner = _normalize_number(owner)
    return bool(
        normalized_sender
        and normalized_owner
        and normalized_sender == normalized_owner
    )


def _sender_hash(sender: str, settings: Settings | None = None) -> str:
    settings = settings or get_settings()
    return hmac.new(
        settings.whatsapp_app_secret.get_secret_value().encode(),
        _normalize_number(sender).encode(),
        hashlib.sha256,
    ).hexdigest()[:16]
