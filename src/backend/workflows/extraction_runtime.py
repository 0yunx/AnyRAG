"""Shared retry, validation, and content-addressed LLM processing runtime."""

import asyncio
from collections.abc import Awaitable, Callable, Mapping
import hashlib
import json
import random
from typing import Protocol, TypeVar

from pydantic import ValidationError

from backend.workflows.graph_extraction import (
    ChunkGraphExtraction,
    validate_extraction_payload,
)


class LlmProcessingError(RuntimeError):
    """Base error for provider and validated LLM processing failures."""


class LlmTransientError(LlmProcessingError):
    """Retryable timeout, rate-limit, connection, or provider 5xx failure."""


class LlmPermanentError(LlmProcessingError):
    """Authentication, configuration, or permanent content failure."""


class GraphExtractionError(LlmProcessingError):
    """Base error for graph extraction model and schema failures."""


class GraphExtractionTransientError(GraphExtractionError, LlmTransientError):
    """Retryable timeout, rate-limit, connection, or provider 5xx failure."""


class GraphExtractionPermanentError(GraphExtractionError, LlmPermanentError):
    """Authentication, configuration, or permanent content failure."""


class GraphExtractionSchemaError(GraphExtractionError):
    """Raised after the single schema repair budget is exhausted."""


class GraphExtractionModel(Protocol):
    async def extract_json(
        self, *, text: str, repair_payload: Mapping[str, object] | None = None
    ) -> Mapping[str, object]: ...


class LlmCache(Protocol):
    async def get(self, cache_key: str) -> str | None: ...

    async def put(self, cache_key: str, payload: str) -> None: ...


ExtractionCache = LlmCache


SleepFunction = Callable[[float], Awaitable[None]]
T = TypeVar("T")


async def retry_llm_call(
    operation: Callable[[], Awaitable[T]],
    *,
    sleep: SleepFunction = asyncio.sleep,
    jitter: Callable[[], float] = random.random,
    max_attempts: int = 3,
    base_delay: float = 1.0,
    max_delay: float = 8.0,
) -> T:
    """Run a provider call with a bounded retry budget and exponential backoff."""
    if max_attempts < 1 or base_delay < 0 or max_delay < base_delay:
        raise ValueError("Invalid LLM retry policy.")
    for attempt in range(max_attempts):
        try:
            return await operation()
        except LlmTransientError:
            if attempt + 1 >= max_attempts:
                raise
            delay = min(max_delay, base_delay * (2**attempt) + jitter())
            await sleep(delay)
    raise LlmTransientError("The LLM retry budget was exhausted.")


def llm_cache_key(
    *, kind: str, content: str, model: str, prompt_version: str, schema_version: str
) -> str:
    normalized = content.replace("\r\n", "\n").replace("\r", "\n")
    payload = "\0".join(
        (
            kind,
            hashlib.sha256(normalized.encode("utf-8")).hexdigest(),
            model,
            prompt_version,
            schema_version,
        )
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def decode_cached_json(raw: str) -> object:
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError) as error:
        raise ValueError("Cached LLM payload is not JSON.") from error


def extraction_cache_key(*, text: str, model: str, prompt_version: str, schema_version: str) -> str:
    return llm_cache_key(
        kind="graph-extraction",
        content=text,
        model=model,
        prompt_version=prompt_version,
        schema_version=schema_version,
    )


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
        return await retry_llm_call(
            lambda: self._client.extract_json(text=text, repair_payload=repair_payload),
            sleep=self._sleep,
            jitter=self._jitter,
        )
