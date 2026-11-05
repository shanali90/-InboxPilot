import asyncio
import hashlib
import hmac
import json
import os
import sys
import time
from pathlib import Path

from httpx import ASGITransport, AsyncClient

os.environ.setdefault("WHATSAPP_MODE", "simulate")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import get_settings
from app.main import app
from app.whatsapp.client import simulated_messages


def _payload(message: dict[str, object]) -> bytes:
    return json.dumps(
        {"object": "whatsapp_business_account", "entry": [{"changes": [{"value": {"messages": [message]}}]}]}
    ).encode()


async def main() -> None:
    settings = get_settings()
    text = sys.argv[1] if len(sys.argv) > 1 else "hi"
    payload = _payload(
        {
            "id": f"simulate-{time.time_ns()}",
            "from": settings.owner_whatsapp_number,
            "type": "text",
            "text": {"body": text},
        }
    )
    signature = hmac.new(
        settings.whatsapp_app_secret.get_secret_value().encode(), payload, hashlib.sha256
    ).hexdigest()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            "/webhook/whatsapp",
            content=payload,
            headers={"X-Hub-Signature-256": f"sha256={signature}"},
        )
    print(response.json())
    for message in simulated_messages:
        print(json.dumps(message.payload, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
