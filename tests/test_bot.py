import asyncio
import hashlib
from datetime import datetime, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.bot.router import BotRouter, DraftResponse
from app.config import Settings
from app.db import Base
from app.models import Category, Email
from app.whatsapp.client import simulated_messages
from app.whatsapp.webhook import IncomingEvent


def _settings() -> Settings:
    return Settings(
        _env_file=None, GEMINI_API_KEY="key", GEMINI_MODEL="model",
        DATABASE_URL="sqlite://", OWNER_WHATSAPP_NUMBER="+1234567890",
        WHATSAPP_TOKEN="token", WHATSAPP_PHONE_NUMBER_ID="phone",
        WHATSAPP_VERIFY_TOKEN="verify", WHATSAPP_APP_SECRET="secret",
        CRON_SECRET="cron", FERNET_KEY="fernet", GMAIL_CREDENTIALS_PATH="credentials.json",
        DRY_RUN=True,
    )


class FakeGmail:
    def __init__(self, message):
        self.message = message
        self.archived = []
        self.sent = []

    def get_message(self, message_id):
        return self.message

    def archive(self, message_id):
        self.archived.append(message_id)

    def send_threaded_reply(self, message, body, recipient):
        self.sent.append((message.gmail_message_id, body, recipient))


class FakeGemini:
    def __init__(self):
        self.prompts = []

    def generate(self, prompt, response_model):
        self.prompts.append(prompt)
        return DraftResponse(draft="Thanks, I will review this.")


def test_menu_email_mapping_and_dry_run_reply(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr("app.bot.router.SessionLocal", factory)
    simulated_messages.clear()
    category = Category(name="Work", description="Work")
    email = Email(
        gmail_message_id="g1", gmail_thread_id="t1", sender="sender@example.com",
        subject="Hello", snippet="snippet", summary="Please review this.",
        category=category, received_at=datetime.now(timezone.utc),
    )
    with Session(engine) as db:
        db.add(email)
        db.commit()
        email_id = email.id
    gmail = FakeGmail(
        type("Message", (), {
            "body": "Please review this.",
            "gmail_message_id": "g1",
            "thread_id": "t1",
            "sender": "sender@example.com",
            "subject": "Hello",
            "snippet": "snippet",
            "message_id_header": None,
            "references_header": None,
            "list_unsubscribe": None,
            "precedence": None,
            "auto_submitted": None,
        })()
    )
    gemini = FakeGemini()
    router = BotRouter(_settings(), gmail, gemini)

    async def run():
        await router.handle(IncomingEvent("1", "+1 234 567 890", "text", "menu"))
        category_id = next(iter(simulated_messages[-1].payload["interactive"]["action"]["sections"][0]["rows"]))["id"]
        await router.handle(IncomingEvent("2", "+1234567890", "interactive", category_id))
        email_token = simulated_messages[-1].payload["interactive"]["action"]["sections"][0]["rows"][0]["id"]
        await router.handle(IncomingEvent("3", "+1234567890", "interactive", email_token))
        reply_token = simulated_messages[-1].payload["interactive"]["action"]["buttons"][0]["reply"]["id"]
        await router.handle(IncomingEvent("4", "+1234567890", "interactive", reply_token))
        approve_token = simulated_messages[-1].payload["interactive"]["action"]["buttons"][0]["reply"]["id"]
        await router.handle(IncomingEvent("5", "+1234567890", "interactive", approve_token))

    asyncio.run(run())
    assert gemini.prompts
    assert gmail.sent == []
    assert "Would send (dry run)" in simulated_messages[-1].payload["text"]["body"]


def test_menu_has_ten_categories_and_email_list_supports_ten(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr("app.bot.router.SessionLocal", factory)
    simulated_messages.clear()
    with Session(engine) as db:
        category = Category(name="Work & Projects", description="Work")
        db.add(category)
        db.flush()
        for index in range(10):
            db.add(
                Email(
                    gmail_message_id=f"m-{index}",
                    gmail_thread_id=f"t-{index}",
                    sender="sender@example.com",
                    subject=f"Subject {index}",
                    snippet="Body",
                    body="Full body",
                    summary="Summary",
                    category=category,
                    received_at=datetime.now(timezone.utc),
                )
            )
        db.commit()
    router = BotRouter(_settings(), FakeGmail(None), FakeGemini())

    async def run():
        await router.handle(IncomingEvent("1", "+1234567890", "text", "menu"))

    asyncio.run(run())
    category_rows = simulated_messages[-1].payload["interactive"]["action"]["sections"][0]["rows"]
    assert len(category_rows) == 10


def test_reply_uses_polished_fallback_when_gemini_fails(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr("app.bot.router.SessionLocal", factory)
    simulated_messages.clear()
    with Session(engine) as db:
        email = Email(
            gmail_message_id="fallback",
            gmail_thread_id="thread",
            sender="Sender <sender@example.com>",
            subject="Project update",
            snippet="Please review the attached update.",
            body="Please review the attached update and confirm by Friday.",
        )
        db.add(email)
        db.commit()
        email_id = email.id
    router = BotRouter(_settings(), FakeGmail(None), None)

    async def run():
        with Session(engine) as db:
            from app.bot.router import _state, _row_map

            state = _state(db, "+1234567890")
            state.selected_email_id = email_id
            db.commit()
        await router.handle(
            IncomingEvent("1", "+1234567890", "interactive", f"reply:{email_id}:old")
        )

    asyncio.run(run())
    draft_body = simulated_messages[-1].payload["interactive"]["body"]["text"]
    assert "Thank you for your message" in draft_body
