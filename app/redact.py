"""Redact secrets and high-risk identifiers before text leaves the process."""

import re
from urllib.parse import parse_qsl, urlsplit

_OTP_CONTEXT = re.compile(
    r"(?i)\b(?:code|otp|verification|verify|passcode|confirmation)\b"
    r"(\s*(?:is|:|-)?\s*)(\d{4,8})\b"
)
_OTP_REVERSE = re.compile(r"(?i)\b(\d{4,8})\s+(?:is\s+)?(?:your\s+)?(?:code|otp)\b")
_CARD = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")
_PASSWORD = re.compile(
    r"(?i)\b(?:password|passwd|passcode|secret)\s*(?:is|:|=)\s*\S+"
)
_LONG_ID = re.compile(r"(?<!\d)\d{9,}(?!\d)")
_URL = re.compile(r"https?://[^\s<>\"]+", re.IGNORECASE)
_BEARER = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{12,}")
_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")
_KEY_ASSIGNMENT = re.compile(
    r"(?i)\b(?:api[_-]?key|access[_-]?token|client[_-]?secret|authorization)\b"
    r"(\s*[:=]\s*)([A-Za-z0-9._~+/=-]{12,})"
)


def _redact_url(match: re.Match[str]) -> str:
    value = match.group(0)
    try:
        parts = urlsplit(value)
        query = parse_qsl(parts.query, keep_blank_values=True)
        sensitive = {"token", "access_token", "auth", "key", "code", "secret", "password"}
        if any(key.lower() in sensitive or any(word in key.lower() for word in ("token", "secret")) for key, _ in query):
            return "[REDACTED_LINK]"
        return value
    except ValueError:
        return "[REDACTED_LINK]"


def redact_text(text: str | None) -> str:
    """Return bounded-risk text suitable for prompts and category bootstrapping."""

    value = text or ""
    value = _URL.sub(_redact_url, value)
    value = _BEARER.sub("Bearer [REDACTED_TOKEN]", value)
    value = _JWT.sub("[REDACTED_TOKEN]", value)
    value = _KEY_ASSIGNMENT.sub(r"\1[REDACTED_TOKEN]", value)
    value = _PASSWORD.sub("[REDACTED_PASSWORD]", value)
    value = _OTP_CONTEXT.sub(r"\1[REDACTED_CODE]", value)
    value = _OTP_REVERSE.sub("[REDACTED_CODE] is your code", value)
    value = _CARD.sub("[REDACTED_CARD]", value)
    return _LONG_ID.sub("[REDACTED_ID]", value)
