"""Dry, in-process conversation demo with fake Gmail and Gemini services."""

import asyncio
import os
import sys
from pathlib import Path

os.environ.setdefault("WHATSAPP_MODE", "simulate")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.bot.router import BotRouter, DraftResponse
from app.categorizer import Classification
from app.config import Settings
from app.db import Base
from app.gmail import ParsedMessage
from app.models import Category, Email
from app.poll import configure_poll_factories, poll_once
from app.whatsapp.client import simulated_messages
from app.whatsapp.webhook import IncomingEvent


class FakeGmail:
    def __init__(self) -> None:
        self.message = ParsedMessage(
            "gmail-1", "thread-1", "sender@example.com", "Please review",
            "Please review the attached plan.", "Please review", "<m1>", None,
        )
        self.sent: list[tuple[str, str]] = []

    def get_message(self, message_id: str) -> ParsedMessage:
        return self.message

    def fetch_recent(self) -> list[ParsedMessage]:
        return [self.message]

    def archive(self, message_id: str) -> None:
        pass

    def send_threaded_reply(self, message: ParsedMessage, body: str, recipient: str) -> None:
        self.sent.append((body, recipient))


class FakeGemini:
    def generate(self, prompt: str, response_model: type):
        if response_model is DraftResponse:
            return DraftResponse(draft="Thanks, I will review it.")
        return Classification(
            category="Work", importance=4, action="needs_reply",
            summary="The sender asks for a review.", reply_needed=True,
            language_detected="en",
        )


def settings() -> Settings:
    return Settings(
        _env_file=None, GEMINI_API_KEY="key", GEMINI_MODEL="model",
        DATABASE_URL="sqlite://", OWNER_WHATSAPP_NUMBER="+1234567890",
        WHATSAPP_TOKEN="token", WHATSAPP_PHONE_NUMBER_ID="phone",
        WHATSAPP_VERIFY_TOKEN="verify", WHATSAPP_APP_SECRET="secret",
        CRON_SECRET="cron", FERNET_KEY="fernet", GMAIL_CREDENTIALS_PATH="credentials.json",
        DRY_RUN=True,
    )


async def main() -> None:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    import app.bot.router as bot_module
    import app.poll as poll_module

    bot_module.SessionLocal = factory
    poll_module.SessionLocal = factory
    fake_gmail = FakeGmail()
    configure_poll_factories(lambda settings: fake_gmail, lambda settings: FakeGemini())
    await poll_once(settings())
    simulated_messages.clear()
    router = BotRouter(settings(), fake_gmail, FakeGemini())

    async def tap_last_list() -> str:
        return simulated_messages[-1].payload["interactive"]["action"]["sections"][0]["rows"][0]["id"]

    async def tap_last_button(index: int = 0) -> str:
        return simulated_messages[-1].payload["interactive"]["action"]["buttons"][index]["reply"]["id"]

    events = [IncomingEvent("1", "+1234567890", "text", "menu")]
    await router.handle(events[0])
    await router.handle(IncomingEvent("2", "+1234567890", "interactive", await tap_last_list()))
    await router.handle(IncomingEvent("3", "+1234567890", "interactive", await tap_last_list()))
    await router.handle(IncomingEvent("4", "+1234567890", "interactive", await tap_last_button()))
    await router.handle(IncomingEvent("5", "+1234567890", "text", "make it shorter"))
    await router.handle(IncomingEvent("6", "+1234567890", "interactive", await tap_last_button()))
    await router.handle(IncomingEvent("7", "+1234567890", "text", "pause"))
    for message in simulated_messages:
        print(message.payload)


if __name__ == "__main__":
    asyncio.run(main())
