"""Interactively check a deployed InboxPilot instance without echoing secrets."""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import time
from datetime import datetime
from getpass import getpass

import httpx


class LiveCheckHTTPError(RuntimeError):
    def __init__(self, endpoint_path: str, status_code: int) -> None:
        super().__init__(f"{endpoint_path} returned HTTP {status_code}")
        self.endpoint_path = endpoint_path
        self.status_code = status_code


def build_signature(app_secret: str, body: bytes) -> str:
    digest = hmac.new(app_secret.encode(), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def _base_url() -> str:
    default = os.environ.get("RENDER_URL", "")
    value = input(f"Render base URL [{default}]: ").strip() or default
    if not value:
        raise ValueError("A Render base URL is required")
    return value.rstrip("/")


def _read_secret(env_name: str, prompt: str) -> tuple[str, str]:
    value = os.environ.get(env_name)
    source = "environment" if value is not None else "prompt"
    if value is None:
        value = getpass(prompt)
    value = value.strip().strip("\"'").strip()
    value = "".join(value.splitlines()).strip()
    print(f"{env_name}: length={len(value)} source={source}")
    return value, source


def _status(client: httpx.Client, base_url: str, cron_secret: str) -> dict:
    endpoint_path = "/cron/status"
    response = client.get(
        f"{base_url}/cron/status",
        headers={"X-Cron-Secret": cron_secret},
    )
    _raise_for_status(response, endpoint_path)
    payload = response.json()
    if not isinstance(payload, dict):
        raise ValueError("status response was not an object")
    return payload


def _status_with_retry(
    client: httpx.Client, base_url: str, cron_secret: str
) -> dict:
    for attempt in range(2):
        try:
            return _status(client, base_url, cron_secret)
        except (httpx.ConnectError, httpx.TimeoutException):
            if attempt:
                print(
                    "Connection timed out after the automatic retry; "
                    "the Render server may still be asleep or unavailable."
                )
                raise
            print(
                "Connection timed out or the server may be asleep; "
                "retrying once in 20 seconds."
            )
            time.sleep(20)
    raise RuntimeError("status request failed")


def _raise_for_status(response: httpx.Response, endpoint_path: str) -> None:
    if response.status_code >= 400:
        raise LiveCheckHTTPError(endpoint_path, response.status_code)


def _http_error_advice(status_code: int) -> str:
    if status_code in {401, 403}:
        return "CRON_SECRET does not match Render"
    if status_code == 404:
        return "this endpoint is not deployed yet, wait for the newest deploy to be Live"
    if status_code == 429:
        return "wait a minute"
    if status_code in {500, 502, 503, 504}:
        return "server error or still starting, check Render Logs and wait for Live"
    return "check the endpoint and Render deployment status"


def _print_http_error(error: LiveCheckHTTPError) -> None:
    print(f"HTTP error: {error.endpoint_path} returned status {error.status_code}")
    print(f"What to fix: {_http_error_advice(error.status_code)}")


def _print_status(payload: dict) -> None:
    boolean_keys = (
        "database_reachable",
        "tables_present",
        "gmail_credentials_json_present_and_valid",
        "gmail_token_present_in_db",
        "gmail_token_decryptable_with_current_fernet_key",
        "dry_run",
        "owner_number_configured",
        "whatsapp_token_present",
        "app_secret_present",
        "verify_token_present",
    )
    for key in boolean_keys:
        value = payload.get(key) is True
        print(f"{'PASS' if value else 'FAIL'} {key}")
    mode_value = payload.get("whatsapp_mode_value", "unset")
    print(f"{'PASS' if mode_value == 'live' else 'FAIL'} whatsapp_mode_value={mode_value}")
    for key in ("config_loaded_at", "app_started_at", "current_utc"):
        value = payload.get(key)
        if isinstance(value, str):
            print(f"{key}: {value}")

    events = payload.get("recent_events", [])
    print("Recent events:")
    if not isinstance(events, list) or not events:
        print("  (none)")
    else:
        local_zone = datetime.now().astimezone().tzinfo
        for event in events:
            if not isinstance(event, dict):
                continue
            timestamp = event.get("timestamp_utc", "unknown")
            try:
                local_time = datetime.fromisoformat(timestamp).astimezone(local_zone)
                timestamp = local_time.isoformat(timespec="seconds")
            except (TypeError, ValueError):
                pass
            details = ""
            if event.get("reason_code") == "reply_failed":
                details = (
                    f" status={event.get('status_code', 'unknown')}"
                    f" meta_error_code={event.get('meta_error_code', 'unknown')}"
                )
            print(
                f"  {timestamp} {event.get('event_type', 'unknown')}"
                f" {event.get('reason_code', 'unknown')}{details}"
            )


def _what_to_fix(payload: dict) -> None:
    fixes: list[str] = []
    mappings = {
        "dry_run": "set DRY_RUN=true in Render; real sending remains disabled",
        "owner_number_configured": "set OWNER_WHATSAPP_NUMBER in Render with country code and digits only",
        "gmail_token_present_in_db": "run scripts/push_token_to_db.py, then re-run this check",
        "gmail_token_decryptable_with_current_fernet_key": "FERNET_KEY in Render must equal the local encryption key",
        "gmail_credentials_json_present_and_valid": "set valid GMAIL_CREDENTIALS_JSON or GMAIL_CLIENT_SECRETS_JSON in Render",
        "database_reachable": "check DATABASE_URL and Neon availability",
        "tables_present": "restart the app so schema creation can run, then check Neon",
        "whatsapp_token_present": "set WHATSAPP_TOKEN in Render",
        "app_secret_present": "set WHATSAPP_APP_SECRET in Render",
        "verify_token_present": "set WHATSAPP_VERIFY_TOKEN in Render",
    }
    mode_value = payload.get("whatsapp_mode_value", "unset")
    if mode_value != "live":
        if mode_value == "other":
            fixes.append("whatsapp_mode_value is other: remove stray whitespace or characters from WHATSAPP_MODE in Render")
        else:
            fixes.append("whatsapp_mode_value is not live: set WHATSAPP_MODE=live in Render")
    for key, action in mappings.items():
        if payload.get(key) is not True:
            fixes.append(action)

    events = payload.get("recent_events", [])
    if isinstance(events, list):
        for event in events:
            if not isinstance(event, dict):
                continue
            reason = event.get("reason_code")
            if reason == "not_owner":
                fixes.append("reason code not_owner: owner number does not match the incoming WhatsApp number")
            elif reason == "signature_invalid":
                fixes.append("reason code signature_invalid: WHATSAPP_APP_SECRET must equal Meta's current App Secret")
            elif reason == "reply_failed":
                status = event.get("status_code")
                code = event.get("meta_error_code")
                if status == 401 or code == 190:
                    fixes.append("reply_failed 401 or Meta error 190: replace the expired WhatsApp token with the permanent System User token")
                elif code == 131030:
                    fixes.append("reply_failed Meta error 131030: add and verify your number on Meta API Setup")
                elif status == 404 or code == 100:
                    fixes.append("reply_failed 404 or Meta error 100: check WHATSAPP_PHONE_NUMBER_ID")
                else:
                    fixes.append("reason code reply_failed: check the safe HTTP status and Meta error code in Render")
            elif reason in {"gmail_token_missing", "gmail_token_decrypt_failed"}:
                fixes.append("Gmail token issue: run scripts/push_token_to_db.py and verify FERNET_KEY in Render")
            elif reason == "gemini_error":
                fixes.append("reason code gemini_error: check GEMINI_API_KEY, GEMINI_MODEL, quota, and API availability")
            elif reason in {"reply_handler_failed", "whatsapp_unreachable"}:
                fixes.append(f"reason code {reason}: check the deployed webhook logs and WhatsApp API availability")
            elif reason == "signature_missing":
                fixes.append("reason code signature_missing: configure Meta to send X-Hub-Signature-256")
            elif reason == "bad_json":
                fixes.append("reason code bad_json: check the Meta webhook payload and deployment version")
            elif reason == "unsupported_type":
                fixes.append("reason code unsupported_type: send a text message or supported WhatsApp interaction")
            elif reason == "status_update_ignored":
                fixes.append("reason code status_update_ignored: this is a delivery status, not an incoming message")
        if not any(
            isinstance(event, dict) and event.get("event_type") == "webhook"
            for event in events
        ):
            fixes.append("no webhook events: check Meta webhook verification and that the messages field is subscribed")
    if payload.get("requests_received") == 0:
        fixes.append(
            "Meta is not delivering messages: check the webhook is verified, the messages field is subscribed, "
            "and that I am messaging the WhatsApp test number from the number added as a recipient."
        )

    started = _parse_timestamp(payload.get("app_started_at"))
    loaded = _parse_timestamp(payload.get("config_loaded_at"))
    if started is not None and loaded is not None and started < loaded:
        fixes.append("app_started_at is older than config_loaded_at: Render needs a redeploy after the variable change")

    print("What to fix:")
    if not fixes:
        print("  Nothing identified.")
    else:
        for fix in dict.fromkeys(fixes):
            print(f"  - {fix}")


def _parse_timestamp(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _send_test_webhook(client: httpx.Client, base_url: str) -> None:
    print("WARNING: this sends a real reply to your phone if the deployment works.")
    app_secret, _ = _read_secret("WHATSAPP_APP_SECRET", "WhatsApp App Secret (hidden): ")
    owner_number, _ = _read_secret(
        "OWNER_WHATSAPP_NUMBER_TEST", "Owner WhatsApp number (hidden): "
    )
    body = json.dumps(
        {
            "entry": [
                {
                    "changes": [
                        {
                            "value": {
                                "messages": [
                                    {
                                        "id": f"live-check-{time.time_ns()}",
                                        "from": owner_number,
                                        "type": "text",
                                        "text": {"body": "hi"},
                                    }
                                ]
                            }
                        }
                    ]
                }
            ]
        },
        separators=(",", ":"),
    ).encode()
    response = client.post(
        f"{base_url}/webhook/whatsapp",
        content=body,
        headers={"X-Hub-Signature-256": build_signature(app_secret, body)},
    )
    _raise_for_status(response, "/webhook/whatsapp")
    print("Test webhook accepted with status 200")
    print("Waiting 10 seconds for background processing...")
    time.sleep(10)


def _selftest(client: httpx.Client, base_url: str, cron_secret: str) -> None:
    response = client.post(
        f"{base_url}/cron/selftest/whatsapp",
        headers={"X-Cron-Secret": cron_secret},
    )
    _raise_for_status(response, "/cron/selftest/whatsapp")
    result = response.json()
    print(
        "Self-test: "
        f"attempted_mode={result.get('attempted_mode', 'unknown')} "
        f"http_status={result.get('http_status', 'unknown')} "
        f"meta_error_code={result.get('meta_error_code', 'unknown')} "
        f"ok={result.get('ok', False)}"
    )
    if result.get("ok") is True:
        print("What to fix: outbound WhatsApp sending works.")
        return
    status = result.get("http_status")
    code = result.get("meta_error_code")
    if status in {401, 403} or code == 190:
        advice = "WhatsApp token invalid or expired; use the permanent System User token"
    elif code == 131030:
        advice = "my number is not on the recipient list; add and verify it in Meta API Setup"
    elif status == 404 or code == 100:
        advice = "wrong WHATSAPP_PHONE_NUMBER_ID"
    elif code == 131047:
        advice = "send 'hi' to the bot first or approve a template"
    else:
        advice = "check Render Logs and the Meta WhatsApp API configuration"
    print(f"What to fix: {advice}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--send-test-webhook", action="store_true")
    parser.add_argument("--selftest", action="store_true")
    args = parser.parse_args()
    try:
        base_url = _base_url()
        cron_secret, _ = _read_secret("CRON_SECRET", "Cron secret (hidden): ")
        if not cron_secret:
            print("CRON_SECRET is empty; provide it through the prompt or environment.")
            return 1
        timeout = httpx.Timeout(10.0)
        with httpx.Client(timeout=timeout) as client:
            deadline = time.monotonic() + 90
            timeout_retry_used = False
            while True:
                try:
                    response = client.get(f"{base_url}/health")
                    if response.is_success:
                        break
                except (httpx.ConnectError, httpx.TimeoutException):
                    if not timeout_retry_used:
                        timeout_retry_used = True
                        print(
                            "Connection timed out or the server may be asleep; "
                            "retrying once in 20 seconds."
                        )
                        time.sleep(20)
                        continue
                    print(
                        "Connection timed out after the automatic retry; "
                        "the Render server may still be asleep or unavailable."
                    )
                    return 1
                if time.monotonic() >= deadline:
                    print("Server did not become ready within 90 seconds.")
                    return 1
                print("waiting for server")
                time.sleep(5)

            if args.send_test_webhook:
                _send_test_webhook(client, base_url)
            if getattr(args, "selftest", False):
                _selftest(client, base_url, cron_secret)
            payload = _status_with_retry(client, base_url, cron_secret)
            _print_status(payload)
            _what_to_fix(payload)
        return 0
    except LiveCheckHTTPError as error:
        _print_http_error(error)
        return 1
    except (httpx.HTTPError, ValueError, json.JSONDecodeError) as error:
        print(f"Live check failed: {type(error).__name__}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
