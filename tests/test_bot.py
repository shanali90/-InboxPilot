import asyncio
import hashlib
from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.bot.router import BotRouter, DraftResponse
from app.config import Settings
from app.db import Base
from app.models import Category, Draft, Email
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


class BrokenGemini:
    def generate(self, prompt, response_model):
        raise RuntimeError("provider unavailable")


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
    assert any(
        "Approved (dry run)" in message.payload.get("text", {}).get("body", "")
        for message in simulated_messages
    )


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


def test_edit_instruction_updates_draft_and_returns_actions(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr("app.bot.router.SessionLocal", factory)
    simulated_messages.clear()
    with Session(engine) as db:
        email = Email(
            gmail_message_id="edit",
            gmail_thread_id="thread",
            sender="Sender <sender@example.com>",
            subject="Project update",
            snippet="Please review.",
            body="Please review and reply.",
            status="draft",
        )
        db.add(email)
        db.flush()
        from app.bot.router import _state
        state = _state(db, "+1234567890")
        draft = Draft(
            email_id=email.id,
            body="Initial draft",
            body_hash="a" * 64,
            recipient="sender@example.com",
        )
        db.add(draft)
        db.flush()
        state.pending_draft_id = draft.id
        state.awaiting_edit = True
        state.edit_email_id = email.id
        db.commit()
        draft_id = draft.id
    router = BotRouter(_settings(), FakeGmail(None), FakeGemini())

    asyncio.run(
        router.handle(
            IncomingEvent("1", "+1234567890", "text", "Make it shorter and ask to meet Tuesday")
        )
    )
    payload = simulated_messages[-1].payload["interactive"]
    assert {button["reply"]["title"] for button in payload["action"]["buttons"]} == {
        "Approve & Send",
        "Edit",
        "Cancel",
    }
    assert "<ORIGINAL_EMAIL>" in router.gemini.prompts[-1]
    with Session(engine) as db:
        assert db.get(Draft, draft_id).body != "Initial draft"


def test_failed_edit_applies_deterministic_fallback(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr("app.bot.router.SessionLocal", factory)
    simulated_messages.clear()
    with Session(engine) as db:
        email = Email(
            gmail_message_id="edit-failure",
            gmail_thread_id="thread",
            sender="Sender <sender@example.com>",
            subject="Project update",
            snippet="Please review.",
            body="Please review and reply.",
        )
        db.add(email)
        db.flush()
        from app.bot.router import _state
        state = _state(db, "+1234567890")
        draft = Draft(
            email_id=email.id,
            body="Keep this draft",
            body_hash=hashlib.sha256(b"Keep this draft").hexdigest(),
            recipient="sender@example.com",
        )
        db.add(draft)
        db.flush()
        state.pending_draft_id = draft.id
        state.awaiting_edit = True
        db.commit()
        draft_id = draft.id
    router = BotRouter(_settings(), FakeGmail(None), BrokenGemini())

    asyncio.run(
        router.handle(IncomingEvent("1", "+1234567890", "text", "Make it shorter"))
    )

    with Session(engine) as db:
        new_body = db.get(Draft, draft_id).body
        assert new_body != "Keep this draft"
        assert "Best regards" in new_body


@pytest.mark.parametrize(
    ("instruction", "expected"),
    [
        ("Ha Kam kare payo baba", "Ha Kam kare payo baba"),
        ('Make it "ha Kam kare pYo baba"', "ha Kam kare pYo baba"),
    ],
)
def test_edit_applies_custom_message(monkeypatch, instruction, expected):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr("app.bot.router.SessionLocal", factory)
    simulated_messages.clear()
    with Session(engine) as db:
        email = Email(
            gmail_message_id=f"custom-{expected}",
            gmail_thread_id="thread",
            sender="Shan Ali <shan@example.com>",
            subject="Testing purposes",
            body="Original context",
        )
        db.add(email)
        db.flush()
        from app.bot.router import _state
        state = _state(db, "+1234567890")
        draft = Draft(
            email_id=email.id,
            body="Initial template",
            body_hash=hashlib.sha256(b"Initial template").hexdigest(),
            recipient="shan@example.com",
        )
        db.add(draft)
        db.flush()
        state.pending_draft_id = draft.id
        state.awaiting_edit = True
        db.commit()
        draft_id = draft.id
    asyncio.run(BotRouter(_settings(), FakeGmail(None), BrokenGemini()).handle(
        IncomingEvent("custom", "+1234567890", "text", instruction)
    ))
    with Session(engine) as db:
        assert expected in db.get(Draft, draft_id).body


def test_edit_shorter_shortens_existing_draft(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr("app.bot.router.SessionLocal", factory)
    simulated_messages.clear()
    old_body = "Hello Shan Ali,\n\nThis is the first sentence. This is extra detail.\n\nBest regards"
    with Session(engine) as db:
        email = Email(
            gmail_message_id="shorter",
            gmail_thread_id="thread",
            sender="Shan Ali <shan@example.com>",
            subject="Testing purposes",
            body="Original context",
        )
        db.add(email)
        db.flush()
        from app.bot.router import _state
        state = _state(db, "+1234567890")
        draft = Draft(
            email_id=email.id,
            body=old_body,
            body_hash=hashlib.sha256(old_body.encode()).hexdigest(),
            recipient="shan@example.com",
        )
        db.add(draft)
        db.flush()
        state.pending_draft_id = draft.id
        state.awaiting_edit = True
        db.commit()
        draft_id = draft.id
    asyncio.run(BotRouter(_settings(), FakeGmail(None), BrokenGemini()).handle(
        IncomingEvent("shorter", "+1234567890", "text", "make it shorter")
    ))
    with Session(engine) as db:
        new_body = db.get(Draft, draft_id).body
        assert len(new_body) < len(old_body)


def test_natural_question_gets_helpful_response(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr("app.bot.router.SessionLocal", factory)
    simulated_messages.clear()
    router = BotRouter(_settings(), FakeGmail(None), FakeGemini())

    asyncio.run(
        router.handle(
            IncomingEvent("1", "+1234567890", "text", "Which emails need my attention?")
        )
    )
    payload = simulated_messages[-1].payload["interactive"]
    assert "Menu" in {
        button["reply"]["title"] for button in payload["action"]["buttons"]
    }


def test_viewed_email_remains_active_until_approval(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr("app.bot.router.SessionLocal", factory)
    simulated_messages.clear()
    with Session(engine) as db:
        category = Category(name="Work", description="Work")
        db.add(category)
        db.flush()
        email = Email(
            gmail_message_id="life",
            gmail_thread_id="thread",
            sender="sender@example.com",
            subject="Lifecycle",
            snippet="Body",
            body="Body",
            category=category,
            status="viewed",
        )
        db.add(email)
        db.commit()
        category_id = category.id
        email_id = email.id
    router = BotRouter(_settings(), FakeGmail(None), FakeGemini())

    async def show_category():
        with Session(engine) as db:
            await router._send_emails(db, "+1234567890", category_id, 0)

    asyncio.run(show_category())
    assert simulated_messages[-1].payload["interactive"]["action"]["sections"][0]["rows"]
    with Session(engine) as db:
        db.get(Email, email_id).status = "approved"
        db.commit()
    asyncio.run(show_category())
    assert "no stored emails" in simulated_messages[-1].payload["text"]["body"]
