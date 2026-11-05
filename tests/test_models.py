from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import Session

from app.db import Base
from app.models import AppState, Category, ConversationState, Draft, Email, Outbox, ProcessedEvent


def test_phase_one_tables_and_basic_relationships() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)

    assert set(inspect(engine).get_table_names()) == {
        "app_state",
        "categories",
        "drafts",
        "emails",
        "outbox",
        "processed_events",
        "conversation_states",
    }

    with Session(engine) as session:
        category = Category(name="Work", description="Work-related messages")
        email = Email(
            gmail_message_id="message-1",
            gmail_thread_id="thread-1",
            sender="sender@example.com",
            subject="A message",
            category=category,
        )
        draft = Draft(
            email=email,
            body="Thanks for your message.",
            body_hash="a" * 64,
        )
        session.add_all([email, draft, ProcessedEvent(provider="whatsapp", event_id="event-1"), AppState(key="paused", value="false")])
        session.commit()

        assert session.query(Email).one().category.name == "Work"
        assert session.query(Category).one().emails[0].gmail_message_id == "message-1"
        assert session.query(Draft).one().email.subject == "A message"
