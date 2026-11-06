import base64
from html.parser import HTMLParser
import re
from dataclasses import dataclass
from email.message import EmailMessage

from googleapiclient.errors import HttpError


@dataclass(frozen=True)
class ParsedMessage:
    gmail_message_id: str
    thread_id: str
    sender: str
    subject: str
    body: str
    snippet: str
    message_id_header: str | None
    references_header: str | None
    list_unsubscribe: str | None = None
    precedence: str | None = None
    auto_submitted: str | None = None


def _header(message: dict, name: str) -> str:
    for item in message.get("payload", {}).get("headers", []):
        if item.get("name", "").lower() == name.lower():
            return item.get("value", "")
    return ""


class _HTMLTextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def _html_to_text(value: str) -> str:
    parser = _HTMLTextParser()
    parser.feed(value)
    return re.sub(r"\s+", " ", " ".join(parser.parts)).strip()


def _decode_body(payload: dict) -> str:
    if payload.get("mimeType") == "text/plain" and payload.get("body", {}).get("data"):
        return base64.urlsafe_b64decode(payload["body"]["data"]).decode(
            "utf-8", errors="replace"
        )
    if payload.get("mimeType") == "text/html" and payload.get("body", {}).get("data"):
        encoded = payload["body"]["data"]
        html = base64.urlsafe_b64decode(encoded).decode("utf-8", errors="replace")
        return _html_to_text(html)
    for part in payload.get("parts", []):
        decoded = _decode_body(part)
        if decoded:
            return decoded
    return ""


def parse_message(message: dict, max_body_chars: int = 100_000) -> ParsedMessage:
    """Parse Gmail metadata and a bounded plain-text body."""

    return ParsedMessage(
        gmail_message_id=message["id"],
        thread_id=message.get("threadId", ""),
        sender=_header(message, "From"),
        subject=_header(message, "Subject"),
        body=_decode_body(message.get("payload", {}))[:max_body_chars],
        snippet=message.get("snippet", ""),
        message_id_header=_header(message, "Message-ID") or None,
        references_header=_header(message, "References") or None,
        list_unsubscribe=_header(message, "List-Unsubscribe") or None,
        precedence=_header(message, "Precedence") or None,
        auto_submitted=_header(message, "Auto-Submitted") or None,
    )


class GmailClient:
    """Small Gmail API adapter with deterministic, testable operations."""

    def __init__(self, service, dry_run: bool = True) -> None:
        self.service = service
        self.dry_run = dry_run

    def fetch_history(self, start_history_id: str) -> list[ParsedMessage]:
        """Fetch messages recorded after a Gmail history ID."""

        try:
            history = (
                self.service.users()
                .history()
                .list(userId="me", startHistoryId=start_history_id, historyTypes=["messageAdded"])
                .execute()
            )
        except HttpError as error:
            if getattr(error.resp, "status", None) == 404:
                return self.fetch_recent(limit=20, newer_than_days=2)
            raise

        ids = {
            item["message"]["id"]
            for entry in history.get("history", [])
            for item in entry.get("messagesAdded", [])
        }
        return [self.get_message(message_id) for message_id in ids]

    def fetch_recent(
        self,
        limit: int = 50,
        newer_than_days: int | None = None,
        unread_only: bool = False,
    ) -> list[ParsedMessage]:
        """Fetch recent message metadata and bodies as a history-expiry fallback."""

        kwargs = {"userId": "me", "maxResults": limit}
        if newer_than_days is not None:
            kwargs["q"] = f"newer_than:{newer_than_days}d"
        if unread_only:
            kwargs["q"] = f"{kwargs.get('q', '')} is:unread".strip()
        response = self.service.users().messages().list(**kwargs).execute()
        return [self.get_message(item["id"]) for item in response.get("messages", [])[:limit]]

    def get_message(self, message_id: str) -> ParsedMessage:
        message = (
            self.service.users()
            .messages()
            .get(userId="me", id=message_id, format="full")
            .execute()
        )
        return parse_message(message)

    def archive(self, message_id: str) -> None:
        """Remove the inbox label unless dry-run mode is enabled."""

        if not self.dry_run:
            self.service.users().messages().modify(
                userId="me", id=message_id, body={"removeLabelIds": ["INBOX"]}
            ).execute()

    def add_label(self, message_id: str, label_id: str) -> None:
        """Add a Gmail label unless dry-run mode is enabled."""

        if not self.dry_run:
            self.service.users().messages().modify(
                userId="me", id=message_id, body={"addLabelIds": [label_id]}
            ).execute()

    def send_threaded_reply(
        self, message: ParsedMessage, body: str, recipient: str
    ) -> None:
        """Send an approved reply to the original sender only."""

        if self.dry_run:
            return
        if not recipient or recipient.lower() not in message.sender.lower():
            raise ValueError("reply recipient must be the original sender")
        if re.search(r"(^|[\s<])no[-_]?reply@", recipient, re.IGNORECASE):
            raise ValueError("refusing to reply to a no-reply address")

        email = EmailMessage()
        email["To"] = recipient
        email["Subject"] = f"Re: {message.subject}" if message.subject else "Re:"
        if message.message_id_header:
            email["In-Reply-To"] = message.message_id_header
            email["References"] = " ".join(
                part
                for part in (message.references_header, message.message_id_header)
                if part
            )
        email.set_content(body)
        raw = base64.urlsafe_b64encode(email.as_bytes()).decode()
        self.service.users().messages().send(
            userId="me",
            body={"raw": raw, "threadId": message.thread_id},
        ).execute()
