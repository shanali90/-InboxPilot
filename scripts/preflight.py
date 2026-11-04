import subprocess
import sys
from pathlib import Path

from cryptography.fernet import Fernet
from pydantic import ValidationError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import Settings

ENV_EXAMPLE = ROOT / ".env.example"
ENV_PATH = ROOT / ".env"


def line(ok: bool, message: str) -> None:
    print(f"{'PASS' if ok else 'FAIL'} {message}")


def protected_files_are_untracked() -> bool:
    protected = (".env", "credentials.json", "token.json", ".venv")
    result = subprocess.run(
        ["git", "ls-files", "--", *protected],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    tracked = result.stdout.splitlines()
    line(not tracked, "protected files are not tracked by Git")
    return not tracked


def missing_or_empty_variables(env_path: Path, names: list[str]) -> set[str]:
    """Return configured variable names that Pydantic Settings rejects."""

    try:
        Settings(_env_file=env_path)
    except ValidationError as error:
        aliases = {
            field_name: str(field.validation_alias or field_name).upper()
            for field_name, field in Settings.model_fields.items()
        }
        rejected = {
            aliases.get(str(item["loc"][0]), str(item["loc"][0]).upper())
            for item in error.errors()
            if item.get("type") in {"missing", "string_too_short", "value_error"}
        }
        return set(names).intersection(rejected)
    return set()


def main() -> int:
    failures = 0
    version = sys.version_info
    version_ok = version >= (3, 12)
    line(version_ok, f"Python version: {version.major}.{version.minor}.{version.micro}")
    failures += not version_ok

    path_ok = "OneDrive" not in str(ROOT)
    line(path_ok, "project path does not contain OneDrive")
    if not path_ok:
        print("FAIL Move the project to a path such as C:\\dev\\InboxPilot")
    failures += not path_ok

    env_ok = ENV_PATH.is_file()
    line(env_ok, ".env exists")
    failures += not env_ok

    names = []
    if ENV_EXAMPLE.is_file():
        names = [
            line_text.split("=", 1)[0].strip()
            for line_text in ENV_EXAMPLE.read_text(encoding="utf-8").splitlines()
            if line_text.strip() and not line_text.lstrip().startswith("#") and "=" in line_text
        ]
    missing = (
        missing_or_empty_variables(ENV_PATH, names)
        if env_ok
        else set(names)
    )
    if missing:
        for name in names:
            if name in missing:
                line(False, f"{name} is missing or empty")
                failures += 1
        settings = None
    else:
        settings = Settings(_env_file=ENV_PATH)
        line(True, "all variables listed in .env.example are present and non-empty")

        try:
            Fernet(settings.fernet_key.get_secret_value().encode())
            line(True, "FERNET_KEY is a valid Fernet key")
        except (ValueError, TypeError):
            line(False, "FERNET_KEY is a valid Fernet key")
            failures += 1

        credentials_path = settings.gmail_credentials_path
        try:
            import json

            data = json.loads(credentials_path.read_text(encoding="utf-8"))
            credentials_ok = credentials_path.is_file() and "installed" in data
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, TypeError):
            credentials_ok = False
        line(credentials_ok, "GMAIL_CREDENTIALS_PATH points to an installed OAuth client JSON")
        failures += not credentials_ok

        dry_run_ok = settings.dry_run is True
        line(dry_run_ok, "DRY_RUN is true")
        failures += not dry_run_ok

    gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
    required_patterns = (".env", "credentials.json", "token.json", "*.db")
    ignore_ok = all(pattern in gitignore for pattern in required_patterns)
    line(ignore_ok, ".gitignore contains required secret and database patterns")
    failures += not ignore_ok
    failures += not protected_files_are_untracked()
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
