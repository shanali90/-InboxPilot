import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from app.config import get_settings
from app.gmail_auth import load_gmail_credentials, refresh_credentials


def fetch_latest_messages(service, limit: int = 5) -> list[tuple[str, str]]:
    """Return only sender and subject for the newest Gmail messages."""

    response = service.users().messages().list(userId="me", maxResults=limit).execute()
    messages = response.get("messages", [])
    result: list[tuple[str, str]] = []
    for message in messages[:limit]:
        data = (
            service.users()
            .messages()
            .get(userId="me", id=message["id"], format="metadata", metadataHeaders=["From", "Subject"])
            .execute()
        )
        headers = {
            header["name"].lower(): header["value"]
            for header in data.get("payload", {}).get("headers", [])
        }
        result.append((headers.get("from", "(unknown sender)"), headers.get("subject", "(no subject)")))
    return result


def main() -> None:
    """Print the five newest messages without printing message bodies."""

    try:
        settings = get_settings()
        credentials = refresh_credentials(load_gmail_credentials(settings))
        service = build("gmail", "v1", credentials=credentials, cache_discovery=False)
        for sender, subject in fetch_latest_messages(service):
            print(f"PASS From: {sender} | Subject: {subject}")
    except HttpError as error:
        print(f"FAIL Gmail API request failed: {error.resp.status}")
        raise SystemExit(1) from error
    except (FileNotFoundError, RuntimeError, ValueError) as error:
        print(f"FAIL {error}")
        raise SystemExit(1) from error


if __name__ == "__main__":
    main()
