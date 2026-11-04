import json

from google.genai import errors

from app.categorizer import Classification
from app.llm.gemini_client import GeminiClient, GeminiFailure


class FakeResponse:
    def __init__(self, text: str) -> None:
        self.text = text


class FakeModels:
    def __init__(self, responses: list[object]) -> None:
        self.responses = iter(responses)
        self.calls = 0

    def generate_content(self, **kwargs):
        self.calls += 1
        response = next(self.responses)
        if isinstance(response, BaseException):
            raise response
        if isinstance(response, FakeResponse):
            return response
        return FakeResponse(response)


class FakeClient:
    def __init__(self, responses: list[object]) -> None:
        self.models = FakeModels(responses)


def _payload(**overrides: object) -> str:
    value = {
        "category": "A category name that is much longer than twenty-four characters",
        "importance": "4",
        "action": "unexpected_action",
        "summary": "One. Two. Three. Four.",
        "reply_needed": False,
        "language_detected": "en",
    }
    value.update(overrides)
    return json.dumps(value)


def test_tolerates_model_shape_variations_and_fenced_json() -> None:
    client = GeminiClient(
        "unused", "test-model", client=FakeClient([f"```json\n{_payload()}\n```"])
    )
    result = client.generate("untrusted", Classification)
    assert result.category == "A category name that is "
    assert result.importance == 4
    assert result.action == "summarize_only"
    assert result.summary == "One. Two. Three."


def test_rate_limit_retries_and_then_succeeds(monkeypatch) -> None:
    rate_limit = errors.APIError(code=429, response_json={"error": {"message": "busy"}})
    fake = FakeClient([rate_limit, FakeResponse(_payload(category="Work"))])
    client = GeminiClient("unused", "test-model", client=fake)
    monkeypatch.setattr("app.llm.gemini_client.time.sleep", lambda _: None)
    result = client.generate("untrusted", Classification)
    assert result.category == "Work"
    assert fake.models.calls == 2
