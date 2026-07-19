"""Cohere remote reranker behind the project-owned async reranker protocol."""

from collections.abc import Sequence
from importlib import import_module
from typing import Any

from backend.retrievers.mixed_retriever import RetrievedContext


class CohereRemoteReranker:
    def __init__(self, *, api_key: str, model: str) -> None:
        cohere = import_module("cohere")
        client_type = getattr(cohere, "AsyncClientV2", None) or getattr(cohere, "AsyncClient")
        self._client: Any = client_type(api_key=api_key)
        self._model = model

    async def rerank(
        self, *, question: str, contexts: Sequence[RetrievedContext], top_n: int
    ) -> Sequence[int]:
        response = await self._client.rerank(
            model=self._model,
            query=question,
            documents=[context.chunk.text for context in contexts],
            top_n=top_n,
        )
        results = getattr(response, "results", ())
        return tuple(int(result.index) for result in results)

    async def ping(self) -> None:
        """Validate remote reranker connectivity without submitting document content."""
        await self._client.models.list(endpoint="rerank", page_size=1)
