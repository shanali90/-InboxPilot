"""Store the local encrypted Gmail refresh token in the configured database."""

from __future__ import annotations

import sys
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import get_settings
from app.db import SessionLocal, ensure_schema
from app.gmail_auth import ENCRYPTED_TOKEN_PATH, _fernet
from app.models import AppState


def main(token_path: Path = ENCRYPTED_TOKEN_PATH) -> int:
    try:
        settings = get_settings()
        hostname = urlparse(settings.database_url).hostname or "unknown"
        print(f"Database host: {hostname}")
        if not token_path.is_file():
            print("Error: no local token found")
            return 1
        encrypted = token_path.read_bytes()
        fernet = _fernet(settings)
        fernet.decrypt(encrypted).decode()
        ensure_schema()
        with SessionLocal() as session:
            state = session.get(AppState, "gmail_refresh_token")
            value = encrypted.decode("utf-8")
            if state is None:
                session.add(AppState(key="gmail_refresh_token", value=value))
            else:
                state.value = value
            session.commit()
            stored = session.get(AppState, "gmail_refresh_token")
            if stored is None:
                print("Error: token read-back failed")
                return 1
            fernet.decrypt(stored.value.encode()).decode()
        print("Token stored successfully")
        print("Read-back OK")
        return 0
    except Exception as error:
        print(f"Error: {type(error).__name__}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
