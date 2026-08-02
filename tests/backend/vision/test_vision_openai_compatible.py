from __future__ import annotations

from typing import Any

import pytest

from backend.composition import VisionSettings
from backend.vision.contracts import VisionPermanentError, VisionTemporaryError
from backend.vision.openai_compatible import OpenAICompatibleVisionDescriber


def _settings() -> VisionSettings:
    return VisionSettings(
        enabled=True,
        api_key="test-key",
        base_url="https://vision.test/v1",
        model="vision-test-model",
        timeout_seconds=5,
    )


class _StubCompletions:
    """Records calls and replays a configured response or exception."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.response: Any = None
        self.error: Exception | None = None

    def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return self.response


def _build(monkeypatch: pytest.MonkeyPatch) -> tuple[OpenAICompatibleVisionDescriber, _StubCompletions]:
    completions = _StubCompletions()

    class _Chat:
        def __init__(self) -> None:
            self.completions = completions

    class _Client:
        def __init__(self, **kwargs: Any) -> None:
            self.chat = _Chat()

        def close(self) -> None:
            return None

    monkeypatch.setattr("backend.vision.openai_compatible.OpenAI", _Client)
    return OpenAICompatibleVisionDescriber(_settings()), completions


def _response(content: str | None) -> Any:
    class _Message:
        def __init__(self) -> None:
            self.content = content

    class _Choice:
        def __init__(self) -> None:
            self.message = _Message()

    class _Response:
        def __init__(self) -> None:
            self.choices = [_Choice()]

    return _Response()


def test_describe_sends_data_uri_and_returns_stripped_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    describer, completions = _build(monkeypatch)
    completions.response = _response("  chart text  ")

    result = describer.describe(image_bytes=b"\x89PNG", mime_type="image/png", hint="a.pdf")

    assert result == "chart text"
    call = completions.calls[0]
    assert call["model"] == "vision-test-model"
    user = call["messages"][1]["content"]
    assert user[0]["text"] == "Image from document: a.pdf"
    assert user[1]["image_url"]["url"].startswith("data:image/png;base64,")


def test_describe_rejects_unsupported_mime_and_empty_bytes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    describer, completions = _build(monkeypatch)
    with pytest.raises(VisionPermanentError):
        describer.describe(image_bytes=b"x", mime_type="image/tiff", hint="h")
    with pytest.raises(VisionPermanentError):
        describer.describe(image_bytes=b"", mime_type="image/png", hint="h")
    assert completions.calls == []


def test_empty_provider_content_is_permanent(monkeypatch: pytest.MonkeyPatch) -> None:
    describer, completions = _build(monkeypatch)
    completions.response = _response(None)
    with pytest.raises(VisionPermanentError):
        describer.describe(image_bytes=b"x", mime_type="image/png", hint="h")


def test_provider_errors_are_classified(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx
    from openai import APIConnectionError, AuthenticationError

    describer, completions = _build(monkeypatch)
    completions.error = APIConnectionError(request=None)  # type: ignore[arg-type]
    with pytest.raises(VisionTemporaryError):
        describer.describe(image_bytes=b"x", mime_type="image/png", hint="h")

    response = httpx.Response(401, request=httpx.Request("POST", "https://vision.test/v1"))
    describer2, completions2 = _build(monkeypatch)
    completions2.error = AuthenticationError(message="nope", response=response, body=None)
    with pytest.raises(VisionPermanentError):
        describer2.describe(image_bytes=b"x", mime_type="image/png", hint="h")
