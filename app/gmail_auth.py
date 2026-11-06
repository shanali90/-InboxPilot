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


class GmailCredentialsMissingError(RuntimeError):
    """Gmail OAuth client configuration is not available."""


class GmailCredentialsInvalidError(RuntimeError):
    """Gmail OAuth client configuration cannot be parsed or used."""


class GmailTokenMissingError(RuntimeError):
    """No encrypted Gmail refresh token is available."""


class GmailTokenDecryptError(RuntimeError):
    """The encrypted Gmail refresh token cannot be decrypted."""


class GmailTokenRevokedError(RuntimeError):
    """The Gmail refresh token was revoked or expired."""


def _fernet(settings: Settings) -> Fernet:
    try:
        return Fernet(settings.fernet_key.get_secret_value().encode())
    except (ValueError, TypeError) as error:
        raise ValueError("FERNET_KEY is not a valid Fernet key") from error


def run_local_login(settings: Settings, token_path: Path = ENCRYPTED_TOKEN_PATH) -> None:
    """Run the local browser OAuth flow and encrypt the refresh token on disk."""

    try:
        use_json_env = (
            settings.gmail_credentials_json is not None
            or settings.gmail_client_secrets_json is not None
            or not settings.gmail_credentials_path.is_file()
        )
        if use_json_env:
            flow = InstalledAppFlow.from_client_config(
                _client_config(settings), scopes=list(GMAIL_SCOPES)
            )
        else:
            flow = InstalledAppFlow.from_client_secrets_file(
                str(settings.gmail_credentials_path), scopes=list(GMAIL_SCOPES)
            )
        credentials = flow.run_local_server(port=0)
    except (OSError, ValueError, KeyError) as error:
        raise GmailTokenDecryptError(
            "Google OAuth client credentials are invalid or the local login failed"
        ) from error

    if not credentials.refresh_token:
        raise GmailTokenDecryptError(
            "Google OAuth did not return a refresh token; revoke access and run login again"
        )

    encrypted = _fernet(settings).encrypt(credentials.refresh_token.encode())
    token_path.write_bytes(encrypted)
    print(f"PASS Encrypted Gmail refresh token saved to {token_path}")


def load_gmail_credentials(
    settings: Settings, token_path: Path = ENCRYPTED_TOKEN_PATH
) -> Credentials:
    """Decrypt the stored refresh token and build credentials for Gmail API calls."""

    refresh_token = _load_refresh_token_from_db(settings)
    if refresh_token is None:
        if token_path.is_file():
            try:
                encrypted = token_path.read_bytes()
                refresh_token = _fernet(settings).decrypt(encrypted).decode()
            except (InvalidToken, UnicodeDecodeError, OSError) as error:
                raise RuntimeError(
                    "Encrypted Gmail token is invalid or unreadable; run login again"
                ) from error
        elif settings.gmail_encrypted_token is not None:
            try:
                encrypted = settings.gmail_encrypted_token.get_secret_value().strip().encode()
                refresh_token = _fernet(settings).decrypt(encrypted).decode()
            except (InvalidToken, UnicodeDecodeError, ValueError) as error:
                raise RuntimeError(
                    "GMAIL_ENCRYPTED_TOKEN is invalid; run login again"
                ) from error
        else:
            raise GmailTokenMissingError("Encrypted Gmail token is not available")

    try:
        client_config = _client_config(settings)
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
        raise GmailCredentialsInvalidError(
            "Google OAuth client credentials are invalid; expected an installed client"
        ) from error


def _client_config(settings: Settings) -> dict:
    """Load OAuth client configuration from hosted env JSON or local file."""

    try:
        if settings.gmail_credentials_json is not None:
            raw = settings.gmail_credentials_json.get_secret_value()
        elif settings.gmail_client_secrets_json is not None:
            raw = settings.gmail_client_secrets_json.get_secret_value()
        else:
            raw = settings.gmail_credentials_path.read_text(encoding="utf-8")
    except FileNotFoundError as error:
        raise GmailCredentialsMissingError(
            "Google OAuth client credentials are not available"
        ) from error
    return json.loads(raw)


def _load_refresh_token_from_db(settings: Settings) -> str | None:
    """Return the decrypted hosted token, or None for local-file fallback."""

    from app.db import SessionLocal, ensure_schema
    from app.models import AppState

    ensure_schema()
    with SessionLocal() as session:
        state = session.get(AppState, "gmail_refresh_token")
        if state is None:
            return None
        try:
            return _fernet(settings).decrypt(state.value.encode()).decode()
        except (InvalidToken, UnicodeDecodeError, ValueError) as error:
            raise GmailTokenDecryptError(
                "Database Gmail token is invalid; run token push again"
            ) from error


def refresh_credentials(credentials: Credentials) -> Credentials:
    """Refresh credentials and provide a clear error for revoked or expired access."""

    try:
        credentials.refresh(_request())
    except RefreshError as error:
        raise GmailTokenRevokedError(
            "Gmail authorization expired or was revoked; run scripts/gmail_login.py again"
        ) from error
    return credentials


def _request():
    from google.auth.transport.requests import Request

    return Request()
