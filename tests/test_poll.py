import asyncio

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.categorizer import Classification
from app.config import Settings
from app.db import Base
from app.gmail import ParsedMessage
from app.gmail_auth import GmailTokenMissingError
from app.models import ProcessedEvent
from app.poll import _notification_payload, cron_poll, poll_once


def _settings() -> Settings:
    return Settings(
        _env_file=None, GEMINI_API_KEY="key", GEMINI_MODEL="model",
        DATABASE_URL="sqlite://", OWNER_WHATSAPP_NUMBER="+1234567890",
        WHATSAPP_TOKEN="token", WHATSAPP_PHONE_NUMBER_ID="phone",
        WHATSAPP_VERIFY_TOKEN="verify", WHATSAPP_APP_SECRET="secret",
        CRON_SECRET="cron", FERNET_KEY="fernet", GMAIL_CREDENTIALS_PATH="credentials.json",
    )


class FakeGmail:
    def __init__(self):
        self.calls = 0
        self.message = ParsedMessage(
            "g1", "t1", "sender@example.com", "Hello", "body", "body", None, None,
        )

    def fetch_recent(self):
        self.calls += 1
        return [self.message]

    def fetch_history(self, history_id):
        self.calls += 1
        return []

    def archive(self, message_id):
        pass


class FakeGemini:
    def generate(self, prompt, response_model):
        return Classification(
            category="Work", importance=2, action="summarize_only",
            summary="A normal message.", reply_needed=False, language_detected="en",
        )


def test_poll_is_idempotent(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr("app.poll.SessionLocal", factory)
    monkeypatch.setattr("app.poll.ensure_schema", lambda: None)
    gmail = FakeGmail()
    monkeypatch.setattr("app.poll._gmail_factory", lambda settings: gmail)
    monkeypatch.setattr("app.poll._gemini_factory", lambda settings: FakeGemini())

    async def run():
        first = await poll_once(_settings())
        second = await poll_once(_settings())
        return first, second

    first, second = asyncio.run(run())
    assert first["processed"] == 1
    assert second["processed"] == 0
    with factory() as db:
        assert len(db.scalars(select(ProcessedEvent).where(ProcessedEvent.provider == "gmail")).all()) == 1


def test_cron_rejects_missing_or_wrong_secret():
    async def run():
        with pytest.raises(HTTPException) as missing:
            await cron_poll(None, _settings())
        with pytest.raises(HTTPException) as wrong:
            await cron_poll("wrong", _settings())
        return missing.value.status_code, wrong.value.status_code

    assert asyncio.run(run()) == (403, 403)


def test_cron_reports_missing_gmail_token(monkeypatch, caplog):
    monkeypatch.setattr("app.poll.ensure_schema", lambda: None)
    monkeypatch.setattr("app.poll._last_poll", 0.0)
    monkeypatch.setattr(
        "app.poll._default_gmail",
        lambda settings: (_ for _ in ()).throw(GmailTokenMissingError("missing token")),
    )

    response = asyncio.run(cron_poll("cron", _settings()))

    assert response.status_code == 503
    assert b'"reason_code":"gmail_token_missing"' in response.body
    assert "reason_code=gmail_token_missing" in caplog.text


def test_notification_has_target_bound_view_reply_archive_actions() -> None:
    from app.models import Email

    email = Email(
        id=42,
        gmail_message_id="message",
        gmail_thread_id="thread",
        sender="sender@example.com",
        subject="Subject",
        snippet="Snippet",
        body="Full body",
    )
    buttons = _notification_payload(email)["interactive"]["action"]["buttons"]
    assert [button["reply"]["title"] for button in buttons] == ["View", "Reply", "Archive"]
    assert all(button["reply"]["id"].split(":")[1] == "42" for button in buttons)
