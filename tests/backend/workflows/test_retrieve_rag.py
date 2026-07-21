"""Independent retrieval diagnostics preserve rank, dedup, and budget decisions."""

import asyncio

from backend.core.contracts import QueryOptions
from backend.logging import InvocationContext
from backend.persistence.graph_repository import AuthoritativeChunk
from backend.rerankers import FallbackReranker
from backend.retrievers.mixed_retriever import (
    KeywordGroups,
    MixedRetrievalResult,
    RawVectorRecall,
    RetrievalDiagnostics,
    RetrievedContext,
)
from backend.workflows.context_budget import ContextBudgeter
from backend.workflows.retrieve_rag import RetrieveRagWorkflow


class Words:
    def count(self, text: str) -> int:
        return len(text.split())

    def truncate(self, text: str, max_tokens: int) -> str:
        return " ".join(text.split()[:max_tokens])


class Retriever:
    async def retrieve(self, **_: object) -> MixedRetrievalResult:
        first = RetrievedContext(
            AuthoritativeChunk(
                "doc-1", "chunk-1", 0, "first source", "guide.md", start_offset=0, end_offset=12
            ),
            ("direct", "entity"),
            ("entity-1",),
            {"direct": 0.8, "entity": 0.9},
            pre_rerank_rank=1,
            duplicate_occurrences=2,
            route_ranks={"direct": 1, "entity": 1},
        )
        second = RetrievedContext(
            AuthoritativeChunk(
                "doc-1", "chunk-2", 1, "second source", "guide.md", start_offset=13, end_offset=26
            ),
            ("direct",),
            (),
            {"direct": 0.7},
            pre_rerank_rank=2,
        )
        third = RetrievedContext(
            AuthoritativeChunk(
                "doc-2", "chunk-3", 0, "third source", "other.md", start_offset=0, end_offset=12
            ),
            ("direct",),
            (),
            {"direct": 0.6},
            pre_rerank_rank=3,
        )
        return MixedRetrievalResult(
            contexts=(first, second, third),
            diagnostics=RetrievalDiagnostics(
                "mix", ("direct", "entity"), KeywordGroups(), False, ()
            ),
            vector_recall=(
                RawVectorRecall("direct", "chunk-1", 1, 0.8, ("chunk-1",)),
                RawVectorRecall("entity", "entity-1", 1, 0.9, ("chunk-1",)),
                RawVectorRecall("direct", "chunk-2", 2, 0.7, ("chunk-2",)),
            ),
        )


class Reranker:
    async def rerank(self, **_: object) -> tuple[int, ...]:
        return (1, 0)


def test_retrieval_reports_vector_and_rerank_rank_changes() -> None:
    async def scenario() -> None:
        workflow = RetrieveRagWorkflow(
            retriever=Retriever(),  # type: ignore[arg-type]
            reranker=FallbackReranker(remote=Reranker(), local=None),  # type: ignore[arg-type]
            budgeter=ContextBudgeter(
                tokenizer=Words(),
                server_max_input_tokens=100,
                reserved_answer_tokens=10,
            ),
        )

        result = await workflow.retrieve(
            question="question",
            options=QueryOptions(similarity_top_k=2, candidate_top_k=3),
            context=InvocationContext("request-1", "/rag/retrieve"),
        )

        assert result.status == "matched"
        assert [(item.route, item.rank, item.score) for item in result.vector_recall] == [
            ("direct", 1, 0.8),
            ("entity", 1, 0.9),
            ("direct", 2, 0.7),
        ]
        reports = {item.chunk_id: item for item in result.candidates}
        assert reports["chunk-1"].rank_change == -1
        assert reports["chunk-1"].duplicate_occurrences == 2
        assert reports["chunk-2"].rank_change == 1
        assert reports["chunk-3"].post_rerank_rank is None
        assert reports["chunk-3"].exclusion_reason == "rerank_not_selected"
        assert result.budget.used_input_tokens <= result.budget.available_prompt_tokens

    asyncio.run(scenario())
