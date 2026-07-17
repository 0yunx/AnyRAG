"""Offline response mapping tests for the LlamaIndex-owned query workflow."""

import asyncio
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
from typing import cast

from cohere.core.api_error import ApiError
from httpx import ConnectError
from llama_index.core import VectorStoreIndex
from llama_index.core.llms.llm import LLM
from llama_index.core.postprocessor.types import BaseNodePostprocessor
import pytest

from backend.core.contracts import QueryOptions, RerankerNetworkError, RerankerServiceError
from backend.logging import InvocationContext, InvocationLogger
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


class MemorySink:
    def __init__(self) -> None:
        self.records: list[dict[str, object]] = []

    def write(self, record: Mapping[str, object]) -> None:
        self.records.append(deepcopy(cast(dict[str, object], record)))


_CONTEXT = InvocationContext("request-1", "/rag/ask")


def _workflow(
    response: FakeResponse | Exception,
) -> tuple[LlamaIndexAnswerWorkflow, FakeIndex, MemorySink, FakeRerankerFactory]:
    index = FakeIndex(response)
    sink = MemorySink()
    reranker_factory = FakeRerankerFactory()
    workflow = LlamaIndexAnswerWorkflow(
        index=cast(VectorStoreIndex, index),
        llm=cast(LLM, object()),
        reranker_factory=reranker_factory,
        rerank_candidate_top_k=20,
        invocation_logger=InvocationLogger(sink),
        provider="openai_compatible",
        model="test-model",
    )
    return workflow, index, sink, reranker_factory


def test_query_workflow_maps_safe_answer_and_source() -> None:
    source = FakeSourceNode(FakeNode("chunk-1", {"document_id": "doc-1", "source_path": "guide.md"}, "source text"), 0.8)
    workflow, index, sink, reranker_factory = _workflow(FakeResponse("Grounded answer", [source]))

    result = asyncio.run(
        workflow.answer(question="What is AnyRAG?", options=QueryOptions(3), context=_CONTEXT)
    )

    assert result.status == "answered"
    assert result.answer == "Grounded answer"
    assert result.sources[0].source_path == "guide.md"
    assert index.top_k == 20
    assert reranker_factory.top_n == 3
    assert index.postprocessors is not None
    final = sink.records[-1]
    assert final["trace_id"] == "request-1"
    assert final["component"] == "llamaindex"
    assert final["outcome"] == "succeeded"
    assert final["message"]["question"] == "What is AnyRAG?"
    assert [stage["name"] for stage in final["result"]["stages"]] == [
        "question_processing", "answer_generation", "citation_mapping",
    ]
    assert final["result"]["sources"][0]["excerpt"] == "source text"


def test_query_workflow_returns_explicit_no_match() -> None:
    workflow, _, _, _ = _workflow(FakeResponse("Ignored model text", []))

    result = asyncio.run(
        workflow.answer(question="Unknown", options=QueryOptions(), context=_CONTEXT)
    )

    assert result.status == "no_match"
    assert result.sources == ()


def test_query_workflow_maps_network_and_service_reranker_failures() -> None:
    for failure, expected in (
        (ConnectError("network unavailable"), RerankerNetworkError),
        (ApiError(status_code=429, body={"detail": "private"}), RerankerServiceError),
    ):
        workflow, _, sink, _ = _workflow(failure)

        with pytest.raises(expected):
            asyncio.run(
                workflow.answer(
                    question="What is AnyRAG?", options=QueryOptions(3), context=_CONTEXT
                )
            )
        assert sink.records[-1]["stage"] == "rerank"
        assert sink.records[-1]["outcome"] == "failed"
