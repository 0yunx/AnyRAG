"""OpenAI-compatible structured graph extraction and description summarization."""

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
import json
import random
from typing import Any, cast

from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AsyncOpenAI,
    AuthenticationError,
    BadRequestError,
    RateLimitError,
)

from backend.composition import LlmSettings
from backend.workflows.extraction_runtime import (
    GraphExtractionPermanentError,
    GraphExtractionTransientError,
    LlmProcessingError,
    LlmCache,
    LlmPermanentError,
    LlmTransientError,
    decode_cached_json,
    llm_cache_key,
    retry_llm_call,
)
from backend.workflows.graph_extraction import extraction_json_schema

_SYSTEM_PROMPT = (
    "Extract entities and undirected relationships from one chunk. Every relationship "
    "endpoint must name an entity in the same response and every item must include direct "
    "text evidence. Return only the requested JSON schema."
)

SleepFunction = Callable[[float], Awaitable[None]]
JitterFunction = Callable[[], float]


def _classify_provider_error(error: Exception, operation: str) -> LlmProcessingError:
    if isinstance(error, (AuthenticationError, BadRequestError)):
        return LlmPermanentError(f"{operation} rejected its configuration or content.")
    if isinstance(error, (APIConnectionError, APITimeoutError, RateLimitError)):
        return LlmTransientError(f"{operation} is temporarily unavailable.")
    if isinstance(error, APIStatusError) and error.status_code >= 500:
        return LlmTransientError(f"{operation} is temporarily unavailable.")
    return LlmPermanentError(f"{operation} failed permanently.")


def _validated_summary(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Description summary must be non-blank text.")
    return value.strip()


def _validated_keyword_payload(value: object) -> str:
    if not isinstance(value, Mapping):
        raise ValueError("Keyword payload must be an object.")
    if set(value) != {"low_level_keywords", "high_level_keywords"}:
        raise ValueError("Keyword payload fields do not match the schema.")
    normalized: dict[str, list[str]] = {}
    for field in ("low_level_keywords", "high_level_keywords"):
        items = value[field]
        if not isinstance(items, list) or any(
            not isinstance(item, str) or not item.strip() for item in items
        ):
            raise ValueError("Keyword payload values must be non-blank string arrays.")
        normalized[field] = [item.strip() for item in items]
    return json.dumps(normalized, ensure_ascii=True, separators=(",", ":"), sort_keys=True)


class OpenAICompatibleGraphExtractionModel:
    def __init__(self, settings: LlmSettings) -> None:
        self._client = AsyncOpenAI(api_key=settings.api_key, base_url=settings.base_url)
        self._model = settings.model

    async def extract_json(
        self, *, text: str, repair_payload: Mapping[str, object] | None = None
    ) -> Mapping[str, object]:
        messages: list[dict[str, str]] = [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": text},
        ]
        if repair_payload is not None:
            messages.append(
                {
                    "role": "user",
                    "content": (
                        "Repair this invalid extraction so every relation endpoint references "
                        "an entity in the same response. Do not invent unsupported evidence:\n"
                        + json.dumps(repair_payload, ensure_ascii=True, separators=(",", ":"))
                    ),
                }
            )
        try:
            response = await self._client.chat.completions.create(
                model=self._model,
                temperature=0,
                messages=cast(Any, messages),
                response_format=cast(
                    Any,
                    {
                        "type": "json_schema",
                        "json_schema": {
                            "name": "entity_relation_extraction",
                            "strict": True,
                            "schema": extraction_json_schema(),
                        },
                    },
                ),
            )
        except (AuthenticationError, BadRequestError) as error:
            raise GraphExtractionPermanentError(
                "The extraction provider rejected its configuration or content."
            ) from error
        except (APIConnectionError, APITimeoutError, RateLimitError) as error:
            raise GraphExtractionTransientError(
                "The extraction provider is temporarily unavailable."
            ) from error
        except APIStatusError as error:
            if error.status_code >= 500:
                raise GraphExtractionTransientError(
                    "The extraction provider is temporarily unavailable."
                ) from error
            raise GraphExtractionPermanentError(
                "The extraction provider rejected the request."
            ) from error
        content = response.choices[0].message.content if response.choices else None
        if not isinstance(content, str):
            raise GraphExtractionPermanentError(
                "The extraction provider returned no structured content."
            )
        try:
            payload: Any = json.loads(content)
        except json.JSONDecodeError as error:
            raise GraphExtractionPermanentError(
                "The extraction provider returned invalid JSON."
            ) from error
        if not isinstance(payload, Mapping):
            raise GraphExtractionPermanentError(
                "The extraction provider returned an invalid object."
            )
        return payload


class OpenAICompatibleDescriptionSummarizer:
    def __init__(
        self,
        settings: LlmSettings,
        *,
        cache: "LlmCache | None" = None,
        prompt_version: str = "description-summary-v1",
        schema_version: str = "description-text-v1",
        sleep: SleepFunction = asyncio.sleep,
        jitter: JitterFunction = random.random,
    ) -> None:
        self._client = AsyncOpenAI(api_key=settings.api_key, base_url=settings.base_url)
        self._model = settings.model
        self._cache = cache
        self._prompt_version = prompt_version
        self._schema_version = schema_version
        self._sleep = sleep
        self._jitter = jitter

    async def __call__(self, kind: str, name: str, descriptions: Sequence[str]) -> str:
        content = f"{kind}: {name}\n" + "\n".join(descriptions)
        cache_key = llm_cache_key(
            kind="description-summary",
            content=content,
            model=self._model,
            prompt_version=self._prompt_version,
            schema_version=self._schema_version,
        )
        if self._cache is not None:
            cached = await self._cache.get(cache_key)
            if cached is not None:
                try:
                    value = decode_cached_json(cached)
                    return _validated_summary(value)
                except (TypeError, ValueError):
                    pass

        async def request() -> str:
            try:
                response = await self._client.chat.completions.create(
                    model=self._model,
                    temperature=0,
                    messages=[
                        {
                            "role": "system",
                            "content": "Merge only supported description facts into one concise description.",
                        },
                        {"role": "user", "content": content},
                    ],
                )
            except Exception as error:
                raise _classify_provider_error(error, "Description summarization") from error
            provider_content = response.choices[0].message.content if response.choices else None
            if not isinstance(provider_content, str) or not provider_content.strip():
                raise LlmPermanentError("Description summarization returned no text.")
            return _validated_summary(provider_content)

        result = await retry_llm_call(request, sleep=self._sleep, jitter=self._jitter)
        if self._cache is not None:
            await self._cache.put(cache_key, json.dumps(result, ensure_ascii=True))
        return result


class OpenAICompatibleKeywordModel:
    """One low-temperature JSON-schema keyword extraction call per query."""

    def __init__(
        self,
        settings: LlmSettings,
        *,
        cache: "LlmCache | None" = None,
        prompt_version: str = "retrieval-keywords-v1",
        schema_version: str = "retrieval-keywords-schema-v1",
        sleep: SleepFunction = asyncio.sleep,
        jitter: JitterFunction = random.random,
    ) -> None:
        self._client = AsyncOpenAI(api_key=settings.api_key, base_url=settings.base_url)
        self._model = settings.model
        self._cache = cache
        self._prompt_version = prompt_version
        self._schema_version = schema_version
        self._sleep = sleep
        self._jitter = jitter

    async def extract_keywords(self, question: str) -> str:
        cache_key = llm_cache_key(
            kind="retrieval-keywords",
            content=question,
            model=self._model,
            prompt_version=self._prompt_version,
            schema_version=self._schema_version,
        )
        if self._cache is not None:
            cached = await self._cache.get(cache_key)
            if cached is not None:
                try:
                    return _validated_keyword_payload(decode_cached_json(cached))
                except (TypeError, ValueError):
                    pass

        async def request() -> str:
            try:
                response = await self._client.chat.completions.create(
                    model=self._model,
                    temperature=0,
                    messages=cast(
                        Any,
                        [
                            {
                                "role": "system",
                                "content": (
                                    "Return low_level_keywords and high_level_keywords as ordered "
                                    "string arrays. Do not include explanations."
                                ),
                            },
                            {"role": "user", "content": question},
                        ],
                    ),
                    response_format=cast(
                        Any,
                        {
                            "type": "json_schema",
                            "json_schema": {
                                "name": "retrieval_keywords",
                                "strict": True,
                                "schema": {
                                    "type": "object",
                                    "properties": {
                                        "low_level_keywords": {
                                            "type": "array",
                                            "items": {"type": "string"},
                                        },
                                        "high_level_keywords": {
                                            "type": "array",
                                            "items": {"type": "string"},
                                        },
                                    },
                                    "required": ["low_level_keywords", "high_level_keywords"],
                                    "additionalProperties": False,
                                },
                            },
                        },
                    ),
                )
            except Exception as error:
                raise _classify_provider_error(error, "Keyword model") from error
            content = response.choices[0].message.content if response.choices else None
            if not isinstance(content, str):
                raise LlmPermanentError("The keyword model returned no content.")
            try:
                return _validated_keyword_payload(json.loads(content))
            except (json.JSONDecodeError, TypeError, ValueError) as error:
                raise LlmPermanentError("The keyword model returned an invalid payload.") from error

        result = await retry_llm_call(request, sleep=self._sleep, jitter=self._jitter)
        if self._cache is not None:
            await self._cache.put(cache_key, result)
        return result


class OpenAICompatibleAnswerGenerator:
    def __init__(self, settings: LlmSettings) -> None:
        self._client = AsyncOpenAI(api_key=settings.api_key, base_url=settings.base_url)
        self._model = settings.model

    async def generate(self, *, question: str, prompt: str) -> str:
        response = await self._client.chat.completions.create(
            model=self._model,
            temperature=0,
            messages=cast(
                Any,
                [
                    {
                        "role": "system",
                        "content": "Answer only from the provided project sources.",
                    },
                    {"role": "user", "content": f"{prompt}\nQuestion: {question}"},
                ],
            ),
        )
        content = response.choices[0].message.content if response.choices else None
        if not isinstance(content, str) or not content.strip():
            raise RuntimeError("The answer model returned no content.")
        return content.strip()
