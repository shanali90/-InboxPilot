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


def build_signature(app_secret: str, body: bytes) -> str:
    digest = hmac.new(app_secret.encode(), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def _base_url() -> str:
    default = os.environ.get("RENDER_URL", "")
    value = input(f"Render base URL [{default}]: ").strip() or default
    if not value:
        raise ValueError("A Render base URL is required")
    return value.rstrip("/")


def _status(client: httpx.Client, base_url: str, cron_secret: str) -> dict:
    response = client.get(
        f"{base_url}/cron/status",
        headers={"X-Cron-Secret": cron_secret},
    )
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict):
        raise ValueError("status response was not an object")
    return payload


def _print_status(payload: dict) -> None:
    boolean_keys = (
        "database_reachable",
        "tables_present",
        "gmail_credentials_json_present_and_valid",
        "gmail_token_present_in_db",
        "gmail_token_decryptable_with_current_fernet_key",
        "whatsapp_mode",
        "dry_run",
        "owner_number_configured",
        "whatsapp_token_present",
        "app_secret_present",
        "verify_token_present",
    )
    for key in boolean_keys:
        value = payload.get(key) is True
        print(f"{'PASS' if value else 'FAIL'} {key}")
    current_utc = payload.get("current_utc")
    if isinstance(current_utc, str):
        print(f"Current UTC: {current_utc}")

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
    if payload.get("whatsapp_mode") != "live":
        fixes.append("whatsapp_mode is not live: set WHATSAPP_MODE=live in Render")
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
            elif reason in {"gmail_token_missing", "gmail_token_decrypt_failed"}:
                fixes.append("Gmail token issue: run scripts/push_token_to_db.py and verify FERNET_KEY in Render")
        if not events:
            fixes.append("no webhook events: check Meta webhook verification and that the messages field is subscribed")

    print("What to fix:")
    if not fixes:
        print("  Nothing identified.")
    else:
        for fix in dict.fromkeys(fixes):
            print(f"  - {fix}")


def _send_test_webhook(client: httpx.Client, base_url: str) -> None:
    print("WARNING: this sends a real reply to your phone if the deployment works.")
    app_secret = getpass("WhatsApp App Secret (hidden): ")
    owner_number = getpass("Owner WhatsApp number (hidden): ")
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
    print(f"Test webhook HTTP status: {response.status_code}")
    if response.is_error:
        print("The test webhook request was rejected; check signature and webhook configuration.")
        return
    print("Waiting 10 seconds for background processing...")
    time.sleep(10)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--send-test-webhook", action="store_true")
    args = parser.parse_args()
    try:
        base_url = _base_url()
        cron_secret = getpass("Cron secret (hidden): ")
        timeout = httpx.Timeout(10.0)
        with httpx.Client(timeout=timeout) as client:
            deadline = time.monotonic() + 90
            while True:
                try:
                    response = client.get(f"{base_url}/health")
                    if response.is_success:
                        break
                except httpx.HTTPError:
                    pass
                if time.monotonic() >= deadline:
                    print("Server did not become ready within 90 seconds.")
                    return 1
                print("waiting for server")
                time.sleep(5)

            if args.send_test_webhook:
                _send_test_webhook(client, base_url)
            payload = _status(client, base_url, cron_secret)
            _print_status(payload)
            _what_to_fix(payload)
        return 0
    except (httpx.HTTPError, ValueError, json.JSONDecodeError) as error:
        print(f"Live check failed: {type(error).__name__}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
