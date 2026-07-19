"""OpenAI-compatible structured graph extraction and description summarization."""

from collections.abc import Mapping, Sequence
import json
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
)
from backend.workflows.graph_extraction import extraction_json_schema

_SYSTEM_PROMPT = (
    "Extract entities and undirected relationships from one chunk. Every relationship "
    "endpoint must name an entity in the same response and every item must include direct "
    "text evidence. Return only the requested JSON schema."
)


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
    def __init__(self, settings: LlmSettings) -> None:
        self._client = AsyncOpenAI(api_key=settings.api_key, base_url=settings.base_url)
        self._model = settings.model

    async def __call__(self, kind: str, name: str, descriptions: Sequence[str]) -> str:
        response = await self._client.chat.completions.create(
            model=self._model,
            temperature=0,
            messages=[
                {
                    "role": "system",
                    "content": "Merge only supported description facts into one concise description.",
                },
                {
                    "role": "user",
                    "content": f"{kind}: {name}\n" + "\n".join(descriptions),
                },
            ],
        )
        content = response.choices[0].message.content if response.choices else None
        if not isinstance(content, str) or not content.strip():
            raise GraphExtractionTransientError("Description summarization returned no text.")
        return content.strip()


class OpenAICompatibleKeywordModel:
    """One low-temperature JSON-schema keyword extraction call per query."""

    def __init__(self, settings: LlmSettings) -> None:
        self._client = AsyncOpenAI(api_key=settings.api_key, base_url=settings.base_url)
        self._model = settings.model

    async def extract_keywords(self, question: str) -> str:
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
        except (AuthenticationError, BadRequestError) as error:
            raise RuntimeError("The keyword model rejected its configuration.") from error
        except (APIConnectionError, APITimeoutError, RateLimitError, APIStatusError) as error:
            raise RuntimeError("The keyword model is unavailable.") from error
        content = response.choices[0].message.content if response.choices else None
        if not isinstance(content, str):
            raise RuntimeError("The keyword model returned no content.")
        return content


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
