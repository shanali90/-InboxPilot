"""Bounded, validated access to Google's Gemini structured-output API."""

from __future__ import annotations

import time
from collections import deque
from threading import Lock
from typing import TypeVar

from google import genai
from google.genai import errors
from google.genai import types
from pydantic import BaseModel, ValidationError

T = TypeVar("T", bound=BaseModel)


class GeminiFailure(Exception):
    def __init__(self, reason: str, cause: Exception | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.cause = cause


class GeminiClient:
    def __init__(
        self,
        api_key: str,
        model: str,
        *,
        timeout_seconds: float = 30,
        requests_per_minute: int = 10,
        max_text_length: int = 12_000,
        client: object | None = None,
        fallback_models: list[str] | None = None,
    ) -> None:
        if requests_per_minute < 1:
            raise ValueError("requests_per_minute must be positive")
        self.model = model
        self.fallback_models = [item for item in (fallback_models or []) if item and item != model]
        self.timeout_seconds = timeout_seconds
        self.max_text_length = max_text_length
        self._requests_per_minute = requests_per_minute
        self._client = client or genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(timeout=int(timeout_seconds * 1000)),
        )
        self._request_times: deque[float] = deque()
        self._limiter_lock = Lock()

    def _wait_for_slot(self) -> None:
        while True:
            with self._limiter_lock:
                now = time.monotonic()
                while self._request_times and now - self._request_times[0] >= 60:
                    self._request_times.popleft()
                if len(self._request_times) < self._requests_per_minute:
                    self._request_times.append(now)
                    return
                wait = 60 - (now - self._request_times[0])
            time.sleep(max(wait, 0.01))

    @property
    def _requests_per_minute(self) -> int:
        return getattr(self, "__requests_per_minute", 10)

    @_requests_per_minute.setter
    def _requests_per_minute(self, value: int) -> None:
        setattr(self, "__requests_per_minute", value)

    def generate(self, prompt: str, response_model: type[T]) -> T:
        """Generate and validate JSON, retrying once after schema validation failure."""

        bounded_prompt = prompt[: self.max_text_length]
        last_error: Exception | None = None
        models = [self.model, *self.fallback_models]
        for model in models:
            self.model = model
            try:
                return self._generate_with_validation(bounded_prompt, response_model)
            except GeminiFailure as error:
                last_error = error
                status = getattr(error.cause, "code", None)
                if status not in {404, 429, 503}:
                    raise
        raise GeminiFailure("all_models_failed", last_error) from last_error

    def _generate_with_validation(self, bounded_prompt: str, response_model: type[T]) -> T:
        last_error: Exception | None = None
        for attempt in range(2):
            self._wait_for_slot()
            try:
                response = self._generate_with_retry(bounded_prompt, response_model)
                raw = getattr(response, "text", response)
                if isinstance(raw, str):
                    raw = raw.strip()
                    if raw.startswith("```"):
                        raw = raw.removeprefix("```json").removeprefix("```").removesuffix("```").strip()
                    if not raw:
                        raise GeminiFailure("empty_response")
                    return response_model.model_validate_json(raw)
                return response_model.model_validate(raw)
            except ValidationError as error:
                last_error = error
                if attempt == 0:
                    continue
                raise GeminiFailure("validation_error", error) from error
            except GeminiFailure as error:
                last_error = error
                if attempt == 0 and error.reason == "empty_response":
                    continue
                raise
        raise ValueError("Gemini request failed") from last_error

    def _generate_with_retry(self, prompt: str, response_model: type[T]) -> object:
        for attempt in range(3):
            try:
                return self._client.models.generate_content(
                    model=self.model,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        response_json_schema=response_model.model_json_schema(),
                        temperature=0,
                    ),
                )
            except (errors.APIError, TimeoutError, ConnectionError) as error:
                status = getattr(error, "code", None) or getattr(error, "status_code", None)
                if isinstance(error, TimeoutError):
                    reason = "timeout"
                elif status == 429:
                    reason = "rate_limit"
                elif status in {500, 502, 503, 504}:
                    reason = "server_overloaded"
                else:
                    reason = "other"
                transient = reason in {"rate_limit", "server_overloaded", "timeout"}
                if not transient or attempt == 2:
                    raise GeminiFailure(reason, error) from error
                time.sleep(2**attempt)
