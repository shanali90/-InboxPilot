from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

import httpx

from app.config import Settings, get_settings

MAX_TEXT = 4096
MAX_INTERACTIVE_BODY = 1024
MAX_LIST_ROWS = 10
MAX_ROW_TITLE = 24
MAX_ROW_DESCRIPTION = 72
MAX_LIST_BUTTON = 20
MAX_REPLY_BUTTONS = 3
MAX_REPLY_BUTTON_TITLE = 20


@dataclass(frozen=True)
class SimulatedMessage:
    recipient: str
    payload: dict[str, Any]


simulated_messages: list[SimulatedMessage] = []


class WhatsAppSendError(RuntimeError):
    def __init__(self, status_code: int | None, error_code: str | int | None) -> None:
        super().__init__("WhatsApp send failed")
        self.status_code = status_code
        self.error_code = error_code


class WhatsAppClient:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    async def send_text(self, recipient: str, text: str) -> dict[str, Any]:
        _check_length("text", text, MAX_TEXT)
        return await self._send(recipient, {"type": "text", "text": {"body": text}})

    async def send_list(
        self,
        recipient: str,
        body: str,
        button: str,
        rows: list[dict[str, str]],
    ) -> dict[str, Any]:
        _check_length("interactive body", body, MAX_INTERACTIVE_BODY)
        _check_length("list button", button, MAX_LIST_BUTTON)
        if len(rows) > MAX_LIST_ROWS:
            raise ValueError("list rows must not exceed 10")
        for row in rows:
            _check_length("row title", row.get("title", ""), MAX_ROW_TITLE)
            _check_length("row description", row.get("description", ""), MAX_ROW_DESCRIPTION)
            if not row.get("id"):
                raise ValueError("each list row requires an id")
        payload = {
            "type": "interactive",
            "interactive": {
                "type": "list",
                "body": {"text": body},
                "action": {"button": button, "sections": [{"rows": rows}]},
            },
        }
        return await self._send(recipient, payload)

    async def send_buttons(
        self,
        recipient: str,
        body: str,
        buttons: list[dict[str, str]],
    ) -> dict[str, Any]:
        _check_length("interactive body", body, MAX_INTERACTIVE_BODY)
        if len(buttons) > MAX_REPLY_BUTTONS:
            raise ValueError("reply buttons must not exceed 3")
        normalized = []
        for button in buttons:
            _check_length("reply button title", button.get("title", ""), MAX_REPLY_BUTTON_TITLE)
            if not button.get("id"):
                raise ValueError("each reply button requires an id")
            normalized.append({"type": "reply", "reply": button})
        payload = {
            "type": "interactive",
            "interactive": {
                "type": "button",
                "body": {"text": body},
                "action": {"buttons": normalized},
            },
        }
        return await self._send(recipient, payload)

    async def send_template(
        self,
        recipient: str,
        name: str | None = None,
        language: str | None = None,
        parameters: list[str] | None = None,
    ) -> dict[str, Any]:
        template: dict[str, Any] = {
            "name": name or self.settings.whatsapp_template_name,
            "language": {"code": language or self.settings.whatsapp_template_lang},
        }
        if parameters:
            template["components"] = [
                {"type": "body", "parameters": [{"type": "text", "text": value} for value in parameters]}
            ]
        return await self._send(recipient, {"type": "template", "template": template})

    async def _send(self, recipient: str, content: dict[str, Any]) -> dict[str, Any]:
        payload = {"messaging_product": "whatsapp", "to": recipient, **content}
        if self.settings.whatsapp_mode == "simulate":
            simulated_messages.append(SimulatedMessage(recipient, payload))
            return {"messages": [{"id": f"simulate-{len(simulated_messages)}"}], "simulated": True}

        url = (
            f"https://graph.facebook.com/{self.settings.whatsapp_api_version}/"
            f"{self.settings.whatsapp_phone_number_id}/messages"
        )
        headers = {"Authorization": f"Bearer {self.settings.whatsapp_token.get_secret_value()}"}
        timeout = httpx.Timeout(15.0)
        async with httpx.AsyncClient(timeout=timeout) as client:
            for attempt in range(3):
                response = await client.post(url, headers=headers, json=payload)
                if response.status_code < 500 and response.status_code != 429:
                    if response.status_code >= 400:
                        raise WhatsAppSendError(
                            response.status_code, _meta_error_code(response)
                        )
                    return response.json()
                if attempt < 2:
                    await asyncio.sleep(2**attempt)
            raise WhatsAppSendError(response.status_code, _meta_error_code(response))
        raise RuntimeError("WhatsApp request failed")


def _check_length(name: str, value: str, limit: int) -> None:
    if not isinstance(value, str):
        raise ValueError(f"{name} must be text")
    if len(value) > limit:
        raise ValueError(f"{name} must be at most {limit} characters")


def _meta_error_code(response: httpx.Response) -> str | int | None:
    try:
        body = response.json()
    except ValueError:
        return None
    error = body.get("error") if isinstance(body, dict) else None
    code = error.get("code") if isinstance(error, dict) else None
    return code if isinstance(code, (str, int)) else None
