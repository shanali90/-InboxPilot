from scripts.gmail_check import fetch_latest_messages
from app.gmail import parse_message


class FakeMessages:
    def list(self, **kwargs):
        return self

    def get(self, **kwargs):
        return self

    def execute(self):
        return {
            "messages": [{"id": "1"}, {"id": "2"}],
            "payload": {
                "headers": [
                    {"name": "From", "value": "sender@example.com"},
                    {"name": "Subject", "value": "Hello"},
                ]
            },
        }


class FakeUsers:
    def messages(self):
        return FakeMessages()


class FakeGmail:
    def users(self):
        return FakeUsers()


def test_fetch_latest_messages_returns_only_sender_and_subject() -> None:
    assert fetch_latest_messages(FakeGmail(), limit=5) == [
        ("sender@example.com", "Hello"),
        ("sender@example.com", "Hello"),
    ]


def test_parse_message_exposes_bulk_headers() -> None:
    parsed = parse_message(
        {
            "id": "message",
            "payload": {
                "headers": [
                    {"name": "List-Unsubscribe", "value": "<https://example.test/unsubscribe>"},
                    {"name": "Precedence", "value": "bulk"},
                ]
            },
        }
    )
    assert parsed.list_unsubscribe == "<https://example.test/unsubscribe>"
    assert parsed.precedence == "bulk"


def test_parse_message_extracts_plain_text_and_html_fallback() -> None:
    import base64

    plain = base64.urlsafe_b64encode(b"Full plain text body with the deadline.").decode()
    parsed = parse_message(
        {
            "id": "plain",
            "payload": {
                "mimeType": "text/plain",
                "body": {"data": plain},
            },
        }
    )
    assert "Full plain text body" in parsed.body

    html = base64.urlsafe_b64encode(
        b"<html><body><h1>Update</h1><p>Deadline Friday.</p></body></html>"
    ).decode()
    parsed_html = parse_message(
        {
            "id": "html",
            "payload": {
                "mimeType": "text/html",
                "body": {"data": html},
            },
        }
    )
    assert parsed_html.body == "Update Deadline Friday."
