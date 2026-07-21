"""Server-owned prompt budget with injected answer-model tokenization."""

from collections.abc import Sequence
from dataclasses import dataclass, replace
import json
from typing import Any, Protocol

from backend.retrievers.mixed_retriever import (
    RetrievedContext,
    RetrievedGraphEntity,
    RetrievedGraphRelation,
)


class ContextTokenizer(Protocol):
    def count(self, text: str) -> int: ...

    def truncate(self, text: str, max_tokens: int) -> str: ...


@dataclass(frozen=True)
class BudgetedPrompt:
    prompt: str
    contexts: tuple[RetrievedContext, ...]
    entities: tuple[RetrievedGraphEntity, ...]
    relations: tuple[RetrievedGraphRelation, ...]
    input_tokens: int
    budget: int
    server_max_input_tokens: int = 0
    requested_max_input_tokens: int = 0
    reserved_answer_tokens: int = 0
    excluded_context_ids: tuple[str, ...] = ()


class ContextBudgeter:
    def __init__(
        self,
        *,
        tokenizer: ContextTokenizer,
        server_max_input_tokens: int,
        reserved_answer_tokens: int,
        entity_max_tokens: int = 2000,
        relation_max_tokens: int = 3000,
    ) -> None:
        if server_max_input_tokens < 1 or not 0 <= reserved_answer_tokens < server_max_input_tokens:
            raise ValueError("Context token budgets are invalid.")
        self._tokenizer = tokenizer
        self._server_max = server_max_input_tokens
        self._reserved = reserved_answer_tokens
        if entity_max_tokens < 1 or relation_max_tokens < 1:
            raise ValueError("Graph context token budgets must be positive.")
        self._entity_max = entity_max_tokens
        self._relation_max = relation_max_tokens

    def build(
        self,
        *,
        question: str,
        contexts: Sequence[RetrievedContext],
        entities: Sequence[RetrievedGraphEntity] = (),
        relations: Sequence[RetrievedGraphRelation] = (),
        client_max_input_tokens: int | None = None,
    ) -> BudgetedPrompt:
        requested = self._server_max if client_max_input_tokens is None else min(
            self._server_max, client_max_input_tokens
        )
        budget = requested - self._reserved
        if budget < 1:
            raise ValueError("Client input budget leaves no room for context.")
        if not entities and not relations:
            return self._build_chunk_only(
                question=question,
                contexts=contexts,
                budget=budget,
                requested=requested,
            )
        prefix = f"Question:\n{question}\n\nEntities:\n"
        relation_header = "Relations:\n"
        source_header = "Sources:\n"
        fixed_tokens = self._tokenizer.count(prefix + relation_header + source_header)
        remaining = max(0, budget - fixed_tokens)

        included_entities: list[RetrievedGraphEntity] = []
        entity_lines: list[str] = []
        entity_remaining = min(self._entity_max, remaining)
        for entity in entities:
            payload: dict[str, Any] = {
                "entity_id": entity.entity_id,
                "display_name": entity.display_name,
                "entity_type": entity.entity_type,
                "description": entity.description,
                "degree": entity.degree,
                "origin": entity.origin,
                "expanded_from": list(entity.expanded_from),
                "vector_score": entity.vector_score,
            }
            fitted = self._fit_json_line(payload, max_tokens=entity_remaining)
            if fitted is None:
                break
            line, fitted_payload = fitted
            entity_lines.append(line)
            included_entities.append(
                replace(entity, description=str(fitted_payload["description"]))
            )
            used = self._tokenizer.count(line)
            entity_remaining -= used
            remaining -= used

        included_relations: list[RetrievedGraphRelation] = []
        relation_lines: list[str] = []
        relation_remaining = min(self._relation_max, remaining)
        for relation in relations:
            payload = {
                "relation_id": relation.relation_id,
                "canonical_source": relation.canonical_source,
                "canonical_target": relation.canonical_target,
                "keywords": list(relation.keywords),
                "description": relation.description,
                "weight": relation.weight,
                "endpoint_degree": relation.endpoint_degree,
                "origin": relation.origin,
                "expanded_from": list(relation.expanded_from),
                "vector_score": relation.vector_score,
            }
            fitted = self._fit_json_line(payload, max_tokens=relation_remaining)
            if fitted is None:
                break
            line, fitted_payload = fitted
            relation_lines.append(line)
            included_relations.append(
                replace(relation, description=str(fitted_payload["description"]))
            )
            used = self._tokenizer.count(line)
            relation_remaining -= used
            remaining -= used

        included_contexts: list[RetrievedContext] = []
        source_lines: list[str] = []
        for context in contexts:
            payload = {
                "chunk_id": context.chunk.chunk_id,
                "source_path": context.chunk.source_path,
                "text": context.chunk.text,
            }
            fitted = self._fit_json_line(payload, max_tokens=remaining, text_field="text")
            if fitted is None:
                break
            line, _ = fitted
            source_lines.append(line)
            included_contexts.append(context)
            remaining -= self._tokenizer.count(line)
            if remaining <= 0:
                break

        def render() -> str:
            return (
                prefix
                + "".join(entity_lines)
                + relation_header
                + "".join(relation_lines)
                + source_header
                + "".join(source_lines)
            )

        prompt = render()
        input_tokens = self._tokenizer.count(prompt)
        while input_tokens > budget and (
            source_lines or relation_lines or entity_lines
        ):
            if source_lines:
                source_lines.pop()
                included_contexts.pop()
            elif relation_lines:
                relation_lines.pop()
                included_relations.pop()
            else:
                entity_lines.pop()
                included_entities.pop()
            prompt = render()
            input_tokens = self._tokenizer.count(prompt)
        if input_tokens > budget:
            prompt = self._tokenizer.truncate(prompt, budget)
            input_tokens = self._tokenizer.count(prompt)
        return BudgetedPrompt(
            prompt,
            tuple(included_contexts),
            tuple(included_entities),
            tuple(included_relations),
            input_tokens,
            budget,
            self._server_max,
            requested,
            self._reserved,
            tuple(
                context.chunk.chunk_id
                for context in contexts
                if context not in included_contexts
            ),
        )

    def _build_chunk_only(
        self,
        *,
        question: str,
        contexts: Sequence[RetrievedContext],
        budget: int,
        requested: int,
    ) -> BudgetedPrompt:
        """Preserve the pre-graph prompt for direct mode and the server kill switch."""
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
        return BudgetedPrompt(
            prompt,
            tuple(included),
            (),
            (),
            input_tokens,
            budget,
            self._server_max,
            requested,
            self._reserved,
            tuple(
                context.chunk.chunk_id
                for context in contexts
                if context not in included
            ),
        )

    def _fit_json_line(
        self,
        payload: dict[str, Any],
        *,
        max_tokens: int,
        text_field: str = "description",
    ) -> tuple[str, dict[str, Any]] | None:
        if max_tokens < 1:
            return None

        def serialize(value: dict[str, Any]) -> str:
            return json.dumps(
                value,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ) + "\n"

        line = serialize(payload)
        if self._tokenizer.count(line) <= max_tokens:
            return line, payload
        original = str(payload[text_field])
        candidate = dict(payload)
        candidate[text_field] = ""
        if self._tokenizer.count(serialize(candidate)) > max_tokens:
            return None
        low, high = 0, self._tokenizer.count(original)
        while low < high:
            middle = (low + high + 1) // 2
            candidate[text_field] = self._tokenizer.truncate(original, middle)
            if self._tokenizer.count(serialize(candidate)) <= max_tokens:
                low = middle
            else:
                high = middle - 1
        candidate[text_field] = self._tokenizer.truncate(original, low)
        return serialize(candidate), candidate

