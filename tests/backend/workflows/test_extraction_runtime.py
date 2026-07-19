"""Retry, repair, and cache extraction behavior stays deterministic and offline."""

import asyncio
from collections.abc import Mapping

from backend.workflows.extraction_runtime import (
    GraphExtractionPermanentError,
    GraphExtractionTransientError,
    RetryingCachedGraphExtractor,
)


class MemoryCache:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    async def get(self, cache_key: str) -> str | None:
        return self.values.get(cache_key)

    async def put(self, cache_key: str, payload: str) -> None:
        self.values[cache_key] = payload


class RepairingClient:
    def __init__(self) -> None:
        self.calls = 0

    async def extract_json(
        self, *, text: str, repair_payload: Mapping[str, object] | None = None
    ) -> Mapping[str, object]:
        del text
        self.calls += 1
        if self.calls == 1:
            raise GraphExtractionTransientError("retry")
        if repair_payload is None:
            return {
                "entities": [{"name": "Azure", "evidence": "Azure"}],
                "relations": [
                    {"source": "Azure", "target": "OAuth", "evidence": "Uses OAuth"}
                ],
            }
        return {
            "entities": [
                {"name": "Azure", "evidence": "Azure"},
                {"name": "OAuth", "evidence": "OAuth"},
            ],
            "relations": [
                {"source": "Azure", "target": "OAuth", "evidence": "Uses OAuth"}
            ],
        }


def test_transient_retry_single_repair_and_revalidated_cache() -> None:
    async def scenario() -> None:
        cache = MemoryCache()
        client = RepairingClient()
        delays: list[float] = []

        async def sleep(delay: float) -> None:
            delays.append(delay)

        extractor = RetryingCachedGraphExtractor(
            client=client,
            model="model",
            prompt_version="prompt-v1",
            schema_version="schema-v1",
            cache=cache,
            sleep=sleep,
            jitter=lambda: 0,
        )
        first = await extractor.extract(chunk_id="chunk-1", text="Azure uses OAuth")
        second = await extractor.extract(chunk_id="chunk-2", text="Azure uses OAuth")
        assert len(first.entities) == len(second.entities) == 2
        assert client.calls == 3
        assert delays == [1]

    asyncio.run(scenario())


def test_permanent_extraction_failure_is_not_retried_or_cached() -> None:
    class PermanentClient:
        def __init__(self) -> None:
            self.calls = 0

        async def extract_json(
            self, *, text: str, repair_payload: Mapping[str, object] | None = None
        ) -> Mapping[str, object]:
            del text, repair_payload
            self.calls += 1
            raise GraphExtractionPermanentError("permanent")

    async def scenario() -> None:
        cache = MemoryCache()
        client = PermanentClient()
        extractor = RetryingCachedGraphExtractor(
            client=client,
            model="model",
            prompt_version="prompt-v1",
            schema_version="schema-v1",
            cache=cache,
        )
        try:
            await extractor.extract(chunk_id="chunk", text="content")
        except GraphExtractionPermanentError:
            pass
        else:
            raise AssertionError("Permanent failure must propagate.")
        assert client.calls == 1
        assert cache.values == {}

    asyncio.run(scenario())
