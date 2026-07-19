"""Server-owned prompt budget with injected answer-model tokenization."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from backend.retrievers.mixed_retriever import RetrievedContext


class ContextTokenizer(Protocol):
    def count(self, text: str) -> int: ...

    def truncate(self, text: str, max_tokens: int) -> str: ...


@dataclass(frozen=True)
class BudgetedPrompt:
    prompt: str
    contexts: tuple[RetrievedContext, ...]
    input_tokens: int
    budget: int


class ContextBudgeter:
    def __init__(
        self,
        *,
        tokenizer: ContextTokenizer,
        server_max_input_tokens: int,
        reserved_answer_tokens: int,
    ) -> None:
        if server_max_input_tokens < 1 or not 0 <= reserved_answer_tokens < server_max_input_tokens:
            raise ValueError("Context token budgets are invalid.")
        self._tokenizer = tokenizer
        self._server_max = server_max_input_tokens
        self._reserved = reserved_answer_tokens

    def build(
        self,
        *,
        question: str,
        contexts: Sequence[RetrievedContext],
        client_max_input_tokens: int | None = None,
    ) -> BudgetedPrompt:
        requested = client_max_input_tokens or self._server_max
        budget = min(self._server_max, requested) - self._reserved
        if budget < 1:
            raise ValueError("Client input budget leaves no room for context.")
        prefix = f"Question:\n{question}\n\nSources:\n"
        remaining = budget - self._tokenizer.count(prefix)
        included: list[RetrievedContext] = []
        blocks: list[str] = []
        for context in contexts:
            header = f"[{context.chunk.source_path}#{context.chunk.chunk_id}]\n"
            header_tokens = self._tokenizer.count(header)
            if remaining <= header_tokens:
                break
            text_tokens = self._tokenizer.count(context.chunk.text)
            allowed = remaining - header_tokens
            text = (
                context.chunk.text
                if text_tokens <= allowed
                else self._tokenizer.truncate(context.chunk.text, allowed)
            )
            if not text:
                break
            block = header + text + "\n\n"
            blocks.append(block)
            included.append(context)
            remaining -= self._tokenizer.count(block)
            if remaining <= 0:
                break
        prompt = prefix + "".join(blocks)
        input_tokens = self._tokenizer.count(prompt)
        while input_tokens > budget and blocks:
            blocks.pop()
            included.pop()
            prompt = prefix + "".join(blocks)
            input_tokens = self._tokenizer.count(prompt)
        if input_tokens > budget:
            prompt = self._tokenizer.truncate(prompt, budget)
            input_tokens = self._tokenizer.count(prompt)
        return BudgetedPrompt(prompt, tuple(included), input_tokens, budget)

