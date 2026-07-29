"""OpenAI-compatible embeddings adapter; SiliconFlow is configuration, not code."""

import math
from typing import Protocol, Sequence

from openai import AsyncOpenAI, OpenAI
from llama_index.core.base.embeddings.base import BaseEmbedding
from pydantic import PrivateAttr

from backend.composition import EmbeddingSettings
from backend.core.contracts import EMBEDDING_DIMENSION, MVP_EMBEDDING_MODEL


class EmbeddingError(RuntimeError):
    """Base failure for the provider-neutral embedding boundary."""


class EmbeddingConfigurationError(EmbeddingError):
    """Raised when an embedding client cannot safely be configured."""


class EmbeddingProviderUnavailableError(EmbeddingError):
    """Raised when the configured provider cannot serve an embedding request."""


class EmbeddingResponseError(EmbeddingError):
    """Raised when a response cannot represent the requested texts exactly."""


class EmbeddingClient(Protocol):
    """Project port replaceable by deterministic test fakes."""

    def embed_texts(self, *, texts: Sequence[str]) -> Sequence[Sequence[float]]: ...


class AsyncEmbeddingClient(Protocol):
    """Async provider boundary used by graph indexing and mixed retrieval."""

    async def embed_texts(self, *, texts: Sequence[str]) -> Sequence[Sequence[float]]: ...

    async def ping(self) -> None: ...


def validate_embedding_vectors(*, texts: Sequence[str], vectors: Sequence[Sequence[float]]) -> None:
    """Accept only ordered, finite BGE-M3 vectors of the fixed MVP dimension."""
    if not texts or any(not text.strip() for text in texts):
        raise EmbeddingResponseError("Embedding inputs must be ordered non-blank text.")
    if len(vectors) != len(texts):
        raise EmbeddingResponseError("Embedding response count does not match its request.")
    for vector in vectors:
        if len(vector) != EMBEDDING_DIMENSION or any(not math.isfinite(value) for value in vector):
            raise EmbeddingResponseError("Embedding response has an invalid BGE-M3 vector.")


class OpenAICompatibleEmbeddingClient:
    """Added adapter: sends ordered batches through the configured compatible endpoint."""

    def __init__(self, settings: EmbeddingSettings) -> None:
        if (
            settings.backend != "openai_compatible"
            or not settings.api_key
            or not settings.base_url
            or settings.model != MVP_EMBEDDING_MODEL
            or settings.batch_size <= 0
        ):
            raise EmbeddingConfigurationError("Invalid MVP embedding settings.")
        self._client = OpenAI(api_key=settings.api_key, base_url=settings.base_url)
        self._model = settings.model

    def embed_texts(self, *, texts: Sequence[str]) -> Sequence[Sequence[float]]:
        try:
            response = self._client.embeddings.create(model=self._model, input=list(texts))
        except Exception as error:
            raise EmbeddingProviderUnavailableError(
                "The embedding provider is unavailable."
            ) from error
        vectors = tuple(item.embedding for item in response.data)
        validate_embedding_vectors(texts=texts, vectors=vectors)
        return vectors


def build_embedding_client(settings: EmbeddingSettings) -> EmbeddingClient:
    """Build the one approved OpenAI-compatible MVP adapter."""
    return OpenAICompatibleEmbeddingClient(settings)


class AsyncOpenAICompatibleEmbeddingClient:
    """Native async adapter that preserves one ordered provider batch."""

    def __init__(self, settings: EmbeddingSettings) -> None:
        if (
            settings.backend != "openai_compatible"
            or not settings.api_key
            or not settings.base_url
            or settings.model != MVP_EMBEDDING_MODEL
            or settings.batch_size <= 0
        ):
            raise EmbeddingConfigurationError("Invalid MVP embedding settings.")
        self._client = AsyncOpenAI(api_key=settings.api_key, base_url=settings.base_url)
        self._model = settings.model

    async def embed_texts(self, *, texts: Sequence[str]) -> Sequence[Sequence[float]]:
        try:
            response = await self._client.embeddings.create(model=self._model, input=list(texts))
        except Exception as error:
            raise EmbeddingProviderUnavailableError(
                "The embedding provider is unavailable."
            ) from error
        vectors = tuple(item.embedding for item in response.data)
        validate_embedding_vectors(texts=texts, vectors=vectors)
        return vectors

    async def ping(self) -> None:
        try:
            await self._client.models.list()
        except Exception as error:
            raise EmbeddingProviderUnavailableError(
                "The embedding provider is unavailable."
            ) from error


def build_async_embedding_client(settings: EmbeddingSettings) -> AsyncEmbeddingClient:
    return AsyncOpenAICompatibleEmbeddingClient(settings)


class OpenAICompatibleLlamaIndexEmbedding(BaseEmbedding):
    """LlamaIndex bridge that delegates to the same validated provider client."""

    _client: EmbeddingClient = PrivateAttr()

    def __init__(self, *, settings: EmbeddingSettings, client: EmbeddingClient) -> None:
        super().__init__(model_name=settings.model, embed_batch_size=settings.batch_size)
        self._client = client

    def _get_query_embedding(self, query: str) -> list[float]:
        return list(self._client.embed_texts(texts=[query])[0])

    async def _aget_query_embedding(self, query: str) -> list[float]:
        return self._get_query_embedding(query)

    def _get_text_embedding(self, text: str) -> list[float]:
        return list(self._client.embed_texts(texts=[text])[0])

    def _get_text_embeddings(self, texts: list[str]) -> list[list[float]]:
        return [list(vector) for vector in self._client.embed_texts(texts=texts)]


def build_llamaindex_embedding(settings: EmbeddingSettings) -> BaseEmbedding:
    """Return an explicitly injected LlamaIndex embedding model without global settings."""
    return OpenAICompatibleLlamaIndexEmbedding(
        settings=settings, client=build_embedding_client(settings)
    )
