"""Offline retry and cache coverage for summary and keyword LLM processing."""

import asyncio
from types import SimpleNamespace
from typing import Any, cast

import httpx
from openai import APITimeoutError
import pytest

from backend.composition import LlmSettings
from backend.extractors.openai_compatible import (
    OpenAICompatibleDescriptionSummarizer,
    OpenAICompatibleKeywordModel,
)
from backend.workflows.extraction_runtime import LlmPermanentError
from backend.workflows.extraction_runtime import llm_cache_key


class MemoryCache:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}
        self.writes = 0

    async def get(self, cache_key: str) -> str | None:
        return self.values.get(cache_key)

    async def put(self, cache_key: str, payload: str) -> None:
        self.writes += 1
        self.values[cache_key] = payload


class FakeCompletions:
    def __init__(self, outcomes: list[object]) -> None:
        self.outcomes = outcomes
        self.calls = 0

    async def create(self, **_: Any) -> object:
        outcome = self.outcomes[self.calls]
        self.calls += 1
        if isinstance(outcome, BaseException):
            raise outcome
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=outcome))])


def _client(outcomes: list[object]) -> tuple[object, FakeCompletions]:
    completions = FakeCompletions(outcomes)
    return SimpleNamespace(chat=SimpleNamespace(completions=completions)), completions


def _settings() -> LlmSettings:
    return LlmSettings("test-key", "https://provider.invalid/v1", "test-model")


def _timeout() -> APITimeoutError:
    return APITimeoutError(request=httpx.Request("POST", "https://provider.invalid/v1"))


def test_summary_retries_replaces_invalid_cache_and_honors_version() -> None:
    async def scenario() -> None:
        cache = MemoryCache()
        delays: list[float] = []

        async def sleep(delay: float) -> None:
            delays.append(delay)

        summarizer = OpenAICompatibleDescriptionSummarizer(
            _settings(), cache=cache, sleep=sleep, jitter=lambda: 0
        )
        client, completions = _client([_timeout(), "  merged facts  "])
        summarizer._client = cast(Any, client)
        cache.values[summary_cache_key()] = '""'

        first = await summarizer("entity", "Azure", ["cloud", "identity"])
        second = await summarizer("entity", "Azure", ["cloud", "identity"])
        assert first == second == "merged facts"
        assert completions.calls == 2
        assert delays == [1]
        assert cache.writes == 1

        changed = OpenAICompatibleDescriptionSummarizer(
            _settings(), cache=cache, prompt_version="description-summary-v2"
        )
        changed_client, changed_completions = _client(["new summary"])
        changed._client = cast(Any, changed_client)
        assert await changed("entity", "Azure", ["cloud", "identity"]) == "new summary"
        assert changed_completions.calls == 1

    asyncio.run(scenario())


def summary_cache_key() -> str:
    return llm_cache_key(
        kind="description-summary",
        content="entity: Azure\ncloud\nidentity",
        model="test-model",
        prompt_version="description-summary-v1",
        schema_version="description-text-v1",
    )


def test_keyword_retries_validates_cache_and_cancellation_does_not_write() -> None:
    async def scenario() -> None:
        cache = MemoryCache()
        cache_key = llm_cache_key(
            kind="retrieval-keywords",
            content="How does identity work?",
            model="test-model",
            prompt_version="retrieval-keywords-v1",
            schema_version="retrieval-keywords-schema-v1",
        )
        cache.values[cache_key] = "not-json"
        delays: list[float] = []

        async def sleep(delay: float) -> None:
            delays.append(delay)

        model = OpenAICompatibleKeywordModel(
            _settings(), cache=cache, sleep=sleep, jitter=lambda: 0
        )
        client, completions = _client(
            [
                _timeout(),
                '{"low_level_keywords":["Azure"],"high_level_keywords":["identity"]}',
            ]
        )
        model._client = cast(Any, client)
        first = await model.extract_keywords("How does identity work?")
        second = await model.extract_keywords("How does identity work?")
        assert first == second
        assert completions.calls == 2
        assert delays == [1]
        assert cache.writes == 1

        cancelled = OpenAICompatibleKeywordModel(_settings(), cache=cache)
        cancelled_client, _ = _client([asyncio.CancelledError()])
        cancelled._client = cast(Any, cancelled_client)
        writes_before = cache.writes
        with pytest.raises(asyncio.CancelledError):
            await cancelled.extract_keywords("cancel this")
        assert cache.writes == writes_before

    asyncio.run(scenario())


def test_malformed_keyword_response_is_permanent_and_not_cached() -> None:
    async def scenario() -> None:
        cache = MemoryCache()
        model = OpenAICompatibleKeywordModel(_settings(), cache=cache)
        client, completions = _client(['{"low_level_keywords":"Azure"}'])
        model._client = cast(Any, client)
        with pytest.raises(LlmPermanentError):
            await model.extract_keywords("question")
        assert completions.calls == 1
        assert cache.writes == 0

    asyncio.run(scenario())


def test_summary_permanent_failure_is_not_retried_or_cached() -> None:
    async def scenario() -> None:
        cache = MemoryCache()
        model = OpenAICompatibleDescriptionSummarizer(_settings(), cache=cache)
        client, completions = _client([ValueError("invalid request")])
        model._client = cast(Any, client)
        with pytest.raises(LlmPermanentError):
            await model("entity", "Azure", ["cloud", "identity"])
        assert completions.calls == 1
        assert cache.writes == 0

    asyncio.run(scenario())
