"""Store the local encrypted Gmail refresh token in the configured database."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import get_settings
from app.db import SessionLocal, ensure_schema
from app.gmail_auth import ENCRYPTED_TOKEN_PATH, _fernet
from app.models import AppState


def main() -> int:
    try:
        settings = get_settings()
        encrypted = ENCRYPTED_TOKEN_PATH.read_bytes()
        _fernet(settings).decrypt(encrypted)
        ensure_schema()
        with SessionLocal() as session:
            state = session.get(AppState, "gmail_refresh_token")
            value = encrypted.decode("utf-8")
            if state is None:
                session.add(AppState(key="gmail_refresh_token", value=value))
            else:
                state.value = value
            session.commit()
        print("PASS: encrypted Gmail token stored in database")
        return 0
    except Exception:
        print("FAIL: could not store encrypted Gmail token")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
