from collections.abc import Generator

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_settings


class Base(DeclarativeBase):
    """Base class for all database models."""


def _engine_kwargs(database_url: str) -> dict[str, object]:
    if database_url.startswith("sqlite"):
        return {"connect_args": {"check_same_thread": False}}
    return {}


settings = get_settings()
engine = create_engine(
    settings.database_url,
    pool_pre_ping=True,
    **_engine_kwargs(settings.database_url),
)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def ensure_schema() -> None:
    """Create tables and add columns introduced after an existing installation."""

    Base.metadata.create_all(engine)
    columns = {column["name"] for column in inspect(engine).get_columns("emails")}
    draft_columns = {column["name"] for column in inspect(engine).get_columns("drafts")}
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
        if "recipient" not in draft_columns:
            connection.execute(text("ALTER TABLE drafts ADD COLUMN recipient VARCHAR(320) NOT NULL DEFAULT ''"))


def get_db() -> Generator[Session, None, None]:
    """Yield a database session and always close it after use."""

    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()
