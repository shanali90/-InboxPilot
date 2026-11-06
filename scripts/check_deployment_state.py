"""Check deployment configuration using environment variables only."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import Settings
from app.diagnostics import deployment_status


def main() -> int:
    try:
        settings = Settings(_env_file=None)
        engine = create_engine(settings.database_url, pool_pre_ping=True)
        status = deployment_status(
            settings,
            engine,
            sessionmaker(bind=engine),
            allow_file_credentials=False,
        )
        print(json.dumps(status, sort_keys=True))
        return 0
    except Exception as error:
        print(json.dumps({"error": type(error).__name__}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
