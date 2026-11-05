"""Smoke-check a deployed InboxPilot instance without printing secrets."""

from __future__ import annotations

import os
import sys

import httpx


def check(base_url: str, secret: str) -> int:
    base_url = base_url.rstrip("/")
    try:
        health = httpx.get(f"{base_url}/health", timeout=10)
        print(f"{'PASS' if health.status_code == 200 else 'FAIL'} /health ({health.status_code})")
        missing = httpx.post(f"{base_url}/cron/poll", timeout=10)
        print(f"{'PASS' if missing.status_code in {401, 403} else 'FAIL'} missing cron secret ({missing.status_code})")
        valid = httpx.post(
            f"{base_url}/cron/poll",
            headers={"X-Cron-Secret": secret},
            timeout=30,
        )
        print(f"{'PASS' if valid.status_code in {200, 429} else 'FAIL'} valid cron secret ({valid.status_code})")
        return 0 if health.status_code == 200 and missing.status_code in {401, 403} and valid.status_code in {200, 429} else 1
    except httpx.HTTPError:
        print("FAIL deployment is unreachable")
        return 1


if __name__ == "__main__":
    base_url = os.environ.get("INBOXPILOT_BASE_URL", "http://127.0.0.1:8000")
    secret = os.environ.get("CRON_SECRET")
    if not secret:
        print("FAIL CRON_SECRET is not set")
        raise SystemExit(1)
    raise SystemExit(check(base_url, secret))
