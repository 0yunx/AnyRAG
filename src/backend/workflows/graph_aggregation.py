"""Deterministic graph aggregation and shared entity/relation summarization."""

from collections import Counter
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Literal

from backend.core.graph import (
    EntityEvidence,
    RelationEvidence,
    canonical_relation_endpoints,
    entity_logical_id,
    normalize_display_name,
    normalize_entity_key,
    normalize_keywords,
    relation_logical_id,
)

DescriptionKind = Literal["entity", "relation"]
SummaryFunction = Callable[[DescriptionKind, str, Sequence[str]], Awaitable[str]]
TokenCounter = Callable[[str], int]


@dataclass(frozen=True)
class SummaryPolicy:
    force_llm_summary_on_merge: int = 8
    summary_max_tokens: int = 1200
    summary_context_size: int = 12000
    separator: str = "\n"


@dataclass(frozen=True)
class EntityAggregate:
    entity_id: str
    normalized_name: str
    display_name: str
    entity_type: str | None
    description: str
    source_chunk_ids: tuple[str, ...]


@dataclass(frozen=True)
class RelationAggregate:
    relation_id: str
    canonical_source: str
    canonical_target: str
    keywords: tuple[str, ...]
    description: str
    weight: int
    source_chunk_ids: tuple[str, ...]


def _default_token_counter(value: str) -> int:
    return len(value.split())


def _deduplicate(values: Sequence[str]) -> list[str]:
    normalized = {value.strip() for value in values if value.strip()}
    return sorted(normalized, key=lambda value: (value.casefold(), value))


def _groups(values: Sequence[str], *, limit: int, token_counter: TokenCounter) -> list[list[str]]:
    groups: list[list[str]] = []
    current: list[str] = []
    current_tokens = 0
    for value in values:
        value_tokens = token_counter(value)
        if current and current_tokens + value_tokens > limit:
            groups.append(current)
            current = []
            current_tokens = 0
        current.append(value)
        current_tokens += value_tokens
    if current:
        groups.append(current)
    return groups


async def summarize_descriptions(
    *,
    kind: DescriptionKind,
    name: str,
    descriptions: Sequence[str],
    summarize: SummaryFunction,
    policy: SummaryPolicy = SummaryPolicy(),
    token_counter: TokenCounter = _default_token_counter,
    fallback: str = "",
) -> str:
    """Apply the shared dedupe/join/direct-summary/map-reduce policy."""
    current = _deduplicate(descriptions)
    if not current:
        return fallback
    if len(current) == 1:
        return current[0]
    total_tokens = sum(token_counter(value) for value in current)
    if (
        len(current) < policy.force_llm_summary_on_merge
        and total_tokens < policy.summary_max_tokens
    ):
        return policy.separator.join(current)
    if total_tokens <= policy.summary_context_size or len(current) <= 2:
        return (await summarize(kind, name, current)).strip()

    previous_total = total_tokens
    while total_tokens > policy.summary_context_size and len(current) > 2:
        reduced: list[str] = []
        for group in _groups(
            current, limit=policy.summary_context_size, token_counter=token_counter
        ):
            reduced.append(
                group[0] if len(group) == 1 else (await summarize(kind, name, group)).strip()
            )
        current = _deduplicate(reduced)
        total_tokens = sum(token_counter(value) for value in current)
        if total_tokens >= previous_total:
            break
        previous_total = total_tokens
    if len(current) == 1:
        return current[0]
    return (await summarize(kind, name, current)).strip()


async def aggregate_entity(
    evidences: Sequence[EntityEvidence],
    *,
    summarize: SummaryFunction,
    policy: SummaryPolicy = SummaryPolicy(),
    token_counter: TokenCounter = _default_token_counter,
) -> EntityAggregate:
    if not evidences:
        raise ValueError("Entity aggregation requires evidence.")
    ordered = sorted(evidences, key=lambda item: (item.chunk_id, item.name.casefold()))
    identity_key = normalize_entity_key(ordered[0].name)
    if any(normalize_entity_key(item.name) != identity_key for item in ordered):
        raise ValueError("Entity evidence contains more than one logical identity.")
    display_name = min(
        (normalize_display_name(item.name) for item in ordered),
        key=lambda value: (value.casefold(), value),
    )
    types = Counter(item.entity_type.strip() for item in ordered if item.entity_type and item.entity_type.strip())
    entity_type = None
    if types:
        entity_type = min(types, key=lambda value: (-types[value], value.casefold(), value))
    description = await summarize_descriptions(
        kind="entity",
        name=display_name,
        descriptions=[item.description for item in ordered],
        summarize=summarize,
        policy=policy,
        token_counter=token_counter,
        fallback=display_name,
    )
    return EntityAggregate(
        entity_id=entity_logical_id(identity_key),
        normalized_name=identity_key,
        display_name=display_name,
        entity_type=entity_type,
        description=description,
        source_chunk_ids=tuple(sorted({item.chunk_id for item in ordered})),
    )


async def aggregate_relation(
    evidences: Sequence[RelationEvidence],
    *,
    summarize: SummaryFunction,
    policy: SummaryPolicy = SummaryPolicy(),
    token_counter: TokenCounter = _default_token_counter,
) -> RelationAggregate:
    if not evidences:
        raise ValueError("Relation aggregation requires evidence.")
    ordered = sorted(evidences, key=lambda item: (item.chunk_id, item.source, item.target))
    endpoints = canonical_relation_endpoints(ordered[0].source, ordered[0].target)
    if any(canonical_relation_endpoints(item.source, item.target) != endpoints for item in ordered):
        raise ValueError("Relation evidence contains more than one logical identity.")
    relation_name = f"{endpoints[0]} <-> {endpoints[1]}"
    description = await summarize_descriptions(
        kind="relation",
        name=relation_name,
        descriptions=[item.description for item in ordered],
        summarize=summarize,
        policy=policy,
        token_counter=token_counter,
    )
    source_chunk_ids = tuple(sorted({item.chunk_id for item in ordered}))
    return RelationAggregate(
        relation_id=relation_logical_id(*endpoints),
        canonical_source=endpoints[0],
        canonical_target=endpoints[1],
        keywords=normalize_keywords(
            keyword for item in ordered for keyword in item.keywords
        ),
        description=description,
        weight=len(source_chunk_ids),
        source_chunk_ids=source_chunk_ids,
    )

