import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import get_settings
from app.gmail_auth import run_local_login


def main() -> None:
    """Authenticate the local Gmail account once and store an encrypted token."""

    try:
        run_local_login(get_settings())
    except (FileNotFoundError, RuntimeError, ValueError) as error:
        print(f"FAIL {error}")
        raise SystemExit(1) from error


if __name__ == "__main__":
    main()
