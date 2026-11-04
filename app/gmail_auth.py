import json
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from google.auth.exceptions import RefreshError
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow

from app.config import Settings

GMAIL_SCOPES = (
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/gmail.send",
)
ENCRYPTED_TOKEN_PATH = Path("encrypted_token.bin")


def _fernet(settings: Settings) -> Fernet:
    try:
        return Fernet(settings.fernet_key.get_secret_value().encode())
    except (ValueError, TypeError) as error:
        raise ValueError("FERNET_KEY is not a valid Fernet key") from error


def run_local_login(settings: Settings, token_path: Path = ENCRYPTED_TOKEN_PATH) -> None:
    """Run the local browser OAuth flow and encrypt the refresh token on disk."""

    credentials_path = settings.gmail_credentials_path
    if not credentials_path.is_file():
        raise FileNotFoundError(
            f"GMAIL_CREDENTIALS_PATH does not exist: {credentials_path}"
        )

    try:
        flow = InstalledAppFlow.from_client_secrets_file(
            str(credentials_path), scopes=list(GMAIL_SCOPES)
        )
        credentials = flow.run_local_server(port=0)
    except (OSError, ValueError, KeyError) as error:
        raise RuntimeError(
            "Google OAuth client credentials are invalid or the local login failed"
        ) from error

    if not credentials.refresh_token:
        raise RuntimeError(
            "Google OAuth did not return a refresh token; revoke access and run login again"
        )

    encrypted = _fernet(settings).encrypt(credentials.refresh_token.encode())
    token_path.write_bytes(encrypted)
    print(f"PASS Encrypted Gmail refresh token saved to {token_path}")


def load_gmail_credentials(
    settings: Settings, token_path: Path = ENCRYPTED_TOKEN_PATH
) -> Credentials:
    """Decrypt the stored refresh token and build credentials for Gmail API calls."""

    if not token_path.is_file():
        raise FileNotFoundError(
            f"Encrypted Gmail token not found: {token_path}; run scripts/gmail_login.py"
        )

    try:
        refresh_token = _fernet(settings).decrypt(token_path.read_bytes()).decode()
    except (InvalidToken, UnicodeDecodeError, OSError) as error:
        raise RuntimeError(
            "Encrypted Gmail token is invalid or unreadable; run login again"
        ) from error

    try:
        client_config = json.loads(settings.gmail_credentials_path.read_text(encoding="utf-8"))
        installed = client_config["installed"]
        return Credentials(
            token=None,
            refresh_token=refresh_token,
            token_uri=installed["token_uri"],
            client_id=installed["client_id"],
            client_secret=installed["client_secret"],
            scopes=list(GMAIL_SCOPES),
        )
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError) as error:
        raise RuntimeError(
            "Google OAuth client credentials are invalid; expected an installed client"
        ) from error


def refresh_credentials(credentials: Credentials) -> Credentials:
    """Refresh credentials and provide a clear error for revoked or expired access."""

    try:
        credentials.refresh(_request())
    except RefreshError as error:
        raise RuntimeError(
            "Gmail authorization expired or was revoked; run scripts/gmail_login.py again"
        ) from error
    return credentials


def _request():
    from google.auth.transport.requests import Request

    return Request()
