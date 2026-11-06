from collections.abc import Generator
import time

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_settings


class Base(DeclarativeBase):
    """Base class for all database models."""


def _engine_kwargs(database_url: str) -> dict[str, object]:
    if database_url.startswith("sqlite"):
        return {"connect_args": {"check_same_thread": False}}
    return {
        "connect_args": {"connect_timeout": 10},
        "pool_size": 5,
        "max_overflow": 5,
    }


settings = get_settings()
engine = create_engine(
    settings.database_url,
    pool_pre_ping=True,
    **_engine_kwargs(settings.database_url),
)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def connect_with_retry(attempts: int = 3) -> None:
    """Wake an idle hosted database, preserving a clear TLS failure message."""

    last_error: Exception | None = None
    for attempt in range(attempts):
        try:
            with engine.connect() as connection:
                connection.execute(text("SELECT 1"))
            return
        except OperationalError as error:
            last_error = error
            if attempt + 1 < attempts:
                time.sleep(2**attempt)
    if last_error is not None and "channel_binding" in str(last_error).lower():
        raise RuntimeError(
            "Neon connection failed with channel_binding=require; verify the psycopg "
            "driver and Neon SSL settings, or remove channel_binding=require only if "
            "your Neon project permits it."
        ) from last_error
    raise RuntimeError("Database connection failed after retries") from last_error


def ensure_schema() -> None:
    """Create tables and add columns introduced after an existing installation."""

    Base.metadata.create_all(engine)
    columns = {column["name"] for column in inspect(engine).get_columns("emails")}
    draft_columns = {column["name"] for column in inspect(engine).get_columns("drafts")}
    conversation_columns = {
        column["name"] for column in inspect(engine).get_columns("conversation_states")
    }
    with engine.begin() as connection:
        if "classification_failure_reason" not in columns:
            connection.execute(
                text("ALTER TABLE emails ADD COLUMN classification_failure_reason VARCHAR(32)")
            )
        if "list_unsubscribe" not in columns:
            connection.execute(text("ALTER TABLE emails ADD COLUMN list_unsubscribe TEXT"))
        if "precedence" not in columns:
            connection.execute(text("ALTER TABLE emails ADD COLUMN precedence VARCHAR(32)"))
        if "sensitive_rule" not in columns:
            connection.execute(text("ALTER TABLE emails ADD COLUMN sensitive_rule VARCHAR(64)"))
        if "auto_submitted" not in columns:
            connection.execute(text("ALTER TABLE emails ADD COLUMN auto_submitted VARCHAR(64)"))
        if "body" not in columns:
            connection.execute(text("ALTER TABLE emails ADD COLUMN body TEXT NOT NULL DEFAULT ''"))
        if "status" not in columns:
            connection.execute(text("ALTER TABLE emails ADD COLUMN status VARCHAR(16) NOT NULL DEFAULT 'unread'"))
        if "recipient" not in draft_columns:
            connection.execute(text("ALTER TABLE drafts ADD COLUMN recipient VARCHAR(320) NOT NULL DEFAULT ''"))
        if "awaiting_edit" not in conversation_columns:
            connection.execute(text("ALTER TABLE conversation_states ADD COLUMN awaiting_edit BOOLEAN NOT NULL DEFAULT FALSE"))
        if "edit_email_id" not in conversation_columns:
            connection.execute(text("ALTER TABLE conversation_states ADD COLUMN edit_email_id INTEGER"))
        if "current_draft_text" not in conversation_columns:
            connection.execute(text("ALTER TABLE conversation_states ADD COLUMN current_draft_text TEXT"))


def get_db() -> Generator[Session, None, None]:
    """Yield a database session and always close it after use."""

    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()
