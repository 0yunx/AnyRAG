"""Retrying, repair-bounded, content-addressed graph extraction runtime."""

import asyncio
from collections.abc import Awaitable, Callable, Mapping
import hashlib
import json
import random
from typing import Protocol

from pydantic import ValidationError

from backend.workflows.graph_extraction import (
    ChunkGraphExtraction,
    validate_extraction_payload,
)


class GraphExtractionError(RuntimeError):
    """Base error for graph extraction model and schema failures."""


class GraphExtractionTransientError(GraphExtractionError):
    """Retryable timeout, rate-limit, connection, or provider 5xx failure."""


class GraphExtractionPermanentError(GraphExtractionError):
    """Authentication, configuration, or permanent content failure."""


class GraphExtractionSchemaError(GraphExtractionError):
    """Raised after the single schema repair budget is exhausted."""


class GraphExtractionModel(Protocol):
    async def extract_json(
        self, *, text: str, repair_payload: Mapping[str, object] | None = None
    ) -> Mapping[str, object]: ...


class ExtractionCache(Protocol):
    async def get(self, cache_key: str) -> str | None: ...

    async def put(self, cache_key: str, payload: str) -> None: ...


SleepFunction = Callable[[float], Awaitable[None]]


def extraction_cache_key(
    *, text: str, model: str, prompt_version: str, schema_version: str
) -> str:
    payload = "\0".join(
        (
            hashlib.sha256(text.encode("utf-8")).hexdigest(),
            model,
            prompt_version,
            schema_version,
        )
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class RetryingCachedGraphExtractor:
    def __init__(
        self,
        *,
        client: GraphExtractionModel,
        model: str,
        prompt_version: str,
        schema_version: str,
        cache: ExtractionCache | None = None,
        sleep: SleepFunction = asyncio.sleep,
        jitter: Callable[[], float] = random.random,
    ) -> None:
        self._client = client
        self._model = model
        self._prompt_version = prompt_version
        self._schema_version = schema_version
        self._cache = cache
        self._sleep = sleep
        self._jitter = jitter

    async def extract(self, *, chunk_id: str, text: str) -> ChunkGraphExtraction:
        del chunk_id  # Provenance is attached after cache validation by the indexing workflow.
        cache_key = extraction_cache_key(
            text=text,
            model=self._model,
            prompt_version=self._prompt_version,
            schema_version=self._schema_version,
        )
        if self._cache is not None:
            cached = await self._cache.get(cache_key)
            if cached is not None:
                try:
                    payload = json.loads(cached)
                    if isinstance(payload, Mapping):
                        return validate_extraction_payload(payload)
                except (json.JSONDecodeError, ValidationError, TypeError, ValueError):
                    pass

        payload = await self._request(text=text)
        try:
            validated = validate_extraction_payload(payload)
        except (ValidationError, ValueError):
            repaired = await self._request(text=text, repair_payload=payload)
            try:
                validated = validate_extraction_payload(repaired)
            except (ValidationError, ValueError) as error:
                raise GraphExtractionSchemaError(
                    "Entity/relation extraction remained invalid after one repair."
                ) from error
        if self._cache is not None:
            await self._cache.put(
                cache_key,
                json.dumps(
                    validated.model_dump(mode="json"),
                    ensure_ascii=True,
                    separators=(",", ":"),
                    sort_keys=True,
                ),
            )
        return validated

    async def _request(
        self, *, text: str, repair_payload: Mapping[str, object] | None = None
    ) -> Mapping[str, object]:
        for attempt in range(3):
            try:
                return await self._client.extract_json(
                    text=text, repair_payload=repair_payload
                )
            except GraphExtractionTransientError:
                if attempt == 2:
                    raise
                await self._sleep((2**attempt) + self._jitter())
            except GraphExtractionPermanentError:
                raise
        raise GraphExtractionTransientError("The extraction retry budget was exhausted.")

