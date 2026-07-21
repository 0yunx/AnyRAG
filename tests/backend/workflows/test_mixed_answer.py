"""Graph-aware answer projection remains structured and chunk-source only."""

import asyncio

from backend.core.contracts import QueryOptions
from backend.logging import InvocationContext
from backend.persistence.graph_repository import AuthoritativeChunk
from backend.rerankers import FallbackReranker
from backend.retrievers.graph_retrieval import GraphMatch
from backend.retrievers.mixed_retriever import (
    KeywordGroups,
    MixedRetrievalResult,
    RetrievalDiagnostics,
    RetrievedContext,
    RetrievedGraphEntity,
    RetrievedGraphRelation,
)
from backend.workflows.context_budget import ContextBudgeter
from backend.workflows.mixed_answer import MixedAnswerWorkflow
from backend.workflows.retrieve_rag import RetrieveRagWorkflow


class Words:
    def count(self, text: str) -> int:
        return len(text.split())

    def truncate(self, text: str, max_tokens: int) -> str:
        return " ".join(text.split()[:max_tokens])


class Retriever:
    async def retrieve(self, **_: object) -> MixedRetrievalResult:
        match = GraphMatch("entity", "relation", "rel-1", "expanded", "ent-1", 0.9)
        return MixedRetrievalResult(
            contexts=(
                RetrievedContext(
                    AuthoritativeChunk("doc-1", "chunk-1", 0, "grounded source", "guide.md"),
                    ("entity",),
                    ("ent-1", "rel-1"),
                    {"entity": 0.9},
                    (match,),
                ),
            ),
            diagnostics=RetrievalDiagnostics(
                "entity", ("entity",), KeywordGroups(("Azure",), ()), False, ()
            ),
            entities=(
                RetrievedGraphEntity(
                    "ent-1", "azure", "Azure", "service", "Cloud service", 2, "vector", (), 0.9
                ),
            ),
            relations=(
                RetrievedGraphRelation(
                    "rel-1",
                    "azure",
                    "oauth",
                    ("supports",),
                    "Supports OAuth",
                    1,
                    3,
                    "expanded",
                    ("ent-1",),
                    0.9,
                ),
            ),
        )


class Reranker:
    async def rerank(self, **_: object) -> tuple[int, ...]:
        return (0,)


class Generator:
    def __init__(self) -> None:
        self.prompt = ""

    async def generate(self, *, question: str, prompt: str) -> str:
        assert question == "question"
        self.prompt = prompt
        return "answer"


def test_answer_projects_budgeted_graph_context_and_chunk_only_sources() -> None:
    async def scenario() -> None:
        generator = Generator()
        retrieval = RetrieveRagWorkflow(
            retriever=Retriever(),  # type: ignore[arg-type]
            reranker=FallbackReranker(remote=Reranker(), local=None),  # type: ignore[arg-type]
            budgeter=ContextBudgeter(
                tokenizer=Words(),
                server_max_input_tokens=100,
                reserved_answer_tokens=10,
                entity_max_tokens=20,
                relation_max_tokens=20,
            ),
        )
        workflow = MixedAnswerWorkflow(
            retrieval=retrieval,
            generator=generator,
        )

        result = await workflow.answer(
            question="question",
            options=QueryOptions(similarity_top_k=1, retrieval_mode="entity"),
            context=InvocationContext("request-1", "/rag/ask"),
        )

        assert result.status == "answered"
        assert [source.chunk_id for source in result.sources] == ["chunk-1"]
        assert result.sources[0].graph_matches[0].expanded_from == "ent-1"
        assert result.graph_context is not None
        assert [entity.entity_id for entity in result.graph_context.entities] == ["ent-1"]
        assert [relation.relation_id for relation in result.graph_context.relations] == ["rel-1"]
        assert "Entities:\n" in generator.prompt
        assert "Relations:\n" in generator.prompt
        assert "Sources:\n" in generator.prompt

    asyncio.run(scenario())
