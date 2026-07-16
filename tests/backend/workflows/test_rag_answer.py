"""Offline response mapping tests for the LlamaIndex-owned query workflow."""

import asyncio
from dataclasses import dataclass
from typing import cast

from cohere.core.api_error import ApiError
from httpx import ConnectError
from llama_index.core import VectorStoreIndex
from llama_index.core.llms.llm import LLM
from llama_index.core.postprocessor.types import BaseNodePostprocessor
import pytest

from backend.core.contracts import QueryOptions, RerankerNetworkError, RerankerServiceError
from backend.workflows.rag_answer import LlamaIndexAnswerWorkflow


@dataclass
class FakeNode:
    node_id: str
    metadata: dict[str, str]
    text: str

    def get_content(self) -> str:
        return self.text


@dataclass
class FakeSourceNode:
    node: FakeNode
    score: float


@dataclass
class FakeResponse:
    response: str
    source_nodes: list[FakeSourceNode]


class FakeQueryEngine:
    def __init__(self, response: FakeResponse | Exception) -> None:
        self._response = response

    async def aquery(self, _: str) -> FakeResponse:
        if isinstance(self._response, Exception):
            raise self._response
        return self._response


class FakeIndex:
    def __init__(self, response: FakeResponse | Exception) -> None:
        self._response = response
        self.top_k: int | None = None
        self.postprocessors: list[object] | None = None

    def as_query_engine(self, **kwargs: object) -> FakeQueryEngine:
        self.top_k = cast(int, kwargs["similarity_top_k"])
        self.postprocessors = cast(list[object], kwargs["node_postprocessors"])
        return FakeQueryEngine(self._response)


class FakeRerankerFactory:
    def __init__(self) -> None:
        self.top_n: int | None = None

    def __call__(self, top_n: int) -> BaseNodePostprocessor:
        self.top_n = top_n
        return cast(BaseNodePostprocessor, object())


def test_query_workflow_maps_safe_answer_and_source() -> None:
    source = FakeSourceNode(FakeNode("chunk-1", {"document_id": "doc-1", "source_path": "guide.md"}, "source text"), 0.8)
    index = FakeIndex(FakeResponse("Grounded answer", [source]))
    reranker_factory = FakeRerankerFactory()
    workflow = LlamaIndexAnswerWorkflow(
        index=cast(VectorStoreIndex, index),
        llm=cast(LLM, object()),
        reranker_factory=reranker_factory,
        rerank_candidate_top_k=20,
    )

    result = asyncio.run(workflow.answer(question="What is AnyRAG?", options=QueryOptions(3)))

    assert result.status == "answered"
    assert result.answer == "Grounded answer"
    assert result.sources[0].source_path == "guide.md"
    assert index.top_k == 20
    assert reranker_factory.top_n == 3
    assert index.postprocessors is not None


def test_query_workflow_returns_explicit_no_match() -> None:
    index = FakeIndex(FakeResponse("Ignored model text", []))
    workflow = LlamaIndexAnswerWorkflow(
        index=cast(VectorStoreIndex, index),
        llm=cast(LLM, object()),
        reranker_factory=FakeRerankerFactory(),
        rerank_candidate_top_k=20,
    )

    result = asyncio.run(workflow.answer(question="Unknown", options=QueryOptions()))

    assert result.status == "no_match"
    assert result.sources == ()


def test_query_workflow_maps_network_and_service_reranker_failures() -> None:
    for failure, expected in (
        (ConnectError("network unavailable"), RerankerNetworkError),
        (ApiError(status_code=429, body={"detail": "private"}), RerankerServiceError),
    ):
        workflow = LlamaIndexAnswerWorkflow(
            index=cast(VectorStoreIndex, FakeIndex(failure)),
            llm=cast(LLM, object()),
            reranker_factory=FakeRerankerFactory(),
            rerank_candidate_top_k=20,
        )

        with pytest.raises(expected):
            asyncio.run(workflow.answer(question="What is AnyRAG?", options=QueryOptions(3)))
