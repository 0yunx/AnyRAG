"""Offline extraction and aggregation behavior for graph indexing."""

import asyncio

from pydantic import ValidationError
import pytest

from backend.core.graph import EntityEvidence, RelationEvidence
from backend.workflows.graph_aggregation import (
    SummaryPolicy,
    aggregate_entity,
    aggregate_relation,
    summarize_descriptions,
)
from backend.workflows.graph_extraction import validate_extraction_payload


def test_extraction_requires_same_chunk_relation_endpoints() -> None:
    with pytest.raises(ValidationError):
        validate_extraction_payload(
            {
                "entities": [{"name": "Azure", "evidence": "Azure is named."}],
                "relations": [
                    {
                        "source": "Azure",
                        "target": "OAuth",
                        "evidence": "Azure supports OAuth.",
                    }
                ],
            }
        )


def test_aggregation_is_idempotent_and_deterministic() -> None:
    calls: list[tuple[str, ...]] = []

    async def summarize(_: str, __: str, descriptions: tuple[str, ...] | list[str]) -> str:
        calls.append(tuple(descriptions))
        return "summary"

    async def scenario() -> None:
        entity = await aggregate_entity(
            [
                EntityEvidence("chunk-2", " azure ", "platform", "Cloud platform"),
                EntityEvidence("chunk-1", "Azure", "product", "Cloud platform"),
                EntityEvidence("chunk-1", "AZURE", "platform", "Authentication"),
            ],
            summarize=summarize,
        )
        assert entity.entity_type == "platform"
        assert entity.source_chunk_ids == ("chunk-1", "chunk-2")
        assert entity.description == "Authentication\nCloud platform"

        relation = await aggregate_relation(
            [
                RelationEvidence("chunk-1", "Azure", "OAuth", "Supports", ("auth",)),
                RelationEvidence("chunk-1", "OAuth", "Azure", "Supports", ("login",)),
                RelationEvidence("chunk-2", "Azure", "OAuth", "Uses", ("auth",)),
            ],
            summarize=summarize,
        )
        assert relation.weight == 2
        assert relation.source_chunk_ids == ("chunk-1", "chunk-2")
        assert relation.keywords == ("auth", "login")
        assert not calls

    asyncio.run(scenario())


def test_summary_threshold_and_map_reduce_share_one_policy() -> None:
    calls: list[tuple[str, ...]] = []

    async def summarize(_: str, __: str, descriptions: tuple[str, ...] | list[str]) -> str:
        calls.append(tuple(descriptions))
        return "reduced"

    async def scenario() -> None:
        result = await summarize_descriptions(
            kind="entity",
            name="Azure",
            descriptions=["one", "two", "three"],
            summarize=summarize,
            policy=SummaryPolicy(
                force_llm_summary_on_merge=2,
                summary_max_tokens=2,
                summary_context_size=2,
            ),
            token_counter=lambda _: 1,
        )
        assert result == "reduced"
        assert calls

    asyncio.run(scenario())

