"""Prompt budget tests prove server caps and source filtering."""

from backend.persistence.graph_repository import AuthoritativeChunk
from backend.retrievers.mixed_retriever import RetrievedContext
from backend.workflows.context_budget import ContextBudgeter


class Words:
    def count(self, text: str) -> int:
        return len(text.split())

    def truncate(self, text: str, max_tokens: int) -> str:
        return " ".join(text.split()[:max_tokens])


def test_context_budget_never_exceeds_server_limit_and_only_returns_included_sources() -> None:
    contexts = tuple(
        RetrievedContext(
            AuthoritativeChunk("doc", f"chunk-{index}", index, "one two three four", "guide.md"),
            ("direct",),
            (),
            {"direct": 0.5},
        )
        for index in range(3)
    )
    result = ContextBudgeter(
        tokenizer=Words(), server_max_input_tokens=14, reserved_answer_tokens=2
    ).build(question="what", contexts=contexts, client_max_input_tokens=14)
    assert result.input_tokens <= result.budget == 12
    assert len(result.contexts) < len(contexts)
    assert all(context.chunk.chunk_id in result.prompt for context in result.contexts)

