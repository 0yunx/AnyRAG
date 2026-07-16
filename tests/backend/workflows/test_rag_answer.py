"""Offline response mapping tests for the LlamaIndex-owned query workflow."""

import asyncio
from dataclasses import dataclass
from typing import cast

from llama_index.core import VectorStoreIndex
from llama_index.core.llms.llm import LLM

from backend.core.contracts import QueryOptions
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
    def __init__(self, response: FakeResponse) -> None:
        self._response = response

    async def aquery(self, _: str) -> FakeResponse:
        return self._response


class FakeIndex:
    def __init__(self, response: FakeResponse) -> None:
        self._response = response
        self.top_k: int | None = None

    def as_query_engine(self, **kwargs: object) -> FakeQueryEngine:
        self.top_k = cast(int, kwargs["similarity_top_k"])
        return FakeQueryEngine(self._response)


def test_query_workflow_maps_safe_answer_and_source() -> None:
    source = FakeSourceNode(FakeNode("chunk-1", {"document_id": "doc-1", "source_path": "guide.md"}, "source text"), 0.8)
    index = FakeIndex(FakeResponse("Grounded answer", [source]))
    workflow = LlamaIndexAnswerWorkflow(index=cast(VectorStoreIndex, index), llm=cast(LLM, object()))

    result = asyncio.run(workflow.answer(question="What is AnyRAG?", options=QueryOptions(3)))

    assert result.status == "answered"
    assert result.answer == "Grounded answer"
    assert result.sources[0].source_path == "guide.md"
    assert index.top_k == 3


def test_query_workflow_returns_explicit_no_match() -> None:
    index = FakeIndex(FakeResponse("Ignored model text", []))
    workflow = LlamaIndexAnswerWorkflow(index=cast(VectorStoreIndex, index), llm=cast(LLM, object()))

    result = asyncio.run(workflow.answer(question="Unknown", options=QueryOptions()))

    assert result.status == "no_match"
    assert result.sources == ()
