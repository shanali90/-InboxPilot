"""Run the read-only classification demo for the ten newest messages."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from googleapiclient.discovery import build

from app.categorizer import bootstrap_categories, classify_email
from app.config import get_settings
from app.db import SessionLocal, ensure_schema
from app.gmail import GmailClient
from app.llm.gemini_client import GeminiClient
from app.models import Email
from app.gmail_auth import load_gmail_credentials, refresh_credentials


def main() -> None:
    if sys.stdout is not None:
        sys.stdout.reconfigure(errors="replace")
    settings = get_settings()
    ensure_schema()
    service = build("gmail", "v1", credentials=refresh_credentials(load_gmail_credentials(settings)), cache_discovery=False)
    gmail = GmailClient(service, dry_run=True)
    llm = GeminiClient(
        settings.gemini_api_key.get_secret_value(), settings.gemini_model,
        requests_per_minute=getattr(settings, "gemini_requests_per_minute", 10),
        max_text_length=getattr(settings, "gemini_max_text_length", 12_000),
    )
    with SessionLocal() as session:
        emails: list[Email] = []
        for message in gmail.fetch_recent(limit=10):
            email = session.query(Email).filter_by(gmail_message_id=message.gmail_message_id).one_or_none()
            if email is None:
                email = Email(
                    gmail_message_id=message.gmail_message_id, gmail_thread_id=message.thread_id,
                    sender=message.sender, subject=message.subject, snippet=message.snippet,
                    list_unsubscribe=message.list_unsubscribe, precedence=message.precedence,
                )
                session.add(email)
                session.flush()
            else:
                email.sender = message.sender
                email.subject = message.subject
                email.snippet = message.snippet
                email.list_unsubscribe = message.list_unsubscribe
                email.precedence = message.precedence
            emails.append(email)
        bootstrap_categories(session, emails, llm)
        for email in emails:
            classify_email(session, email, llm)
            print(f"sender: {email.sender}")
            print(f"subject: {email.subject}")
            print(f"category: {email.category.name if email.category else 'unclassified'}")
            print(f"importance: {email.importance}")
            print(f"action: {email.action}")
            print(f"matched_rule: {email.sensitive_rule or 'none'}")


if __name__ == "__main__":
    main()
