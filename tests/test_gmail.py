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
