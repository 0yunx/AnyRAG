"""Prompt budget tests prove server caps and source filtering."""

import json

from backend.persistence.graph_repository import AuthoritativeChunk
from backend.retrievers.mixed_retriever import (
    RetrievedContext,
    RetrievedGraphEntity,
    RetrievedGraphRelation,
)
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
    assert "Entities:" not in result.prompt
    assert "Relations:" not in result.prompt
    assert result.prompt.startswith("Question:\nwhat\n\nSources:\n")


def test_graph_sections_are_valid_bounded_json_lines_and_unused_budget_flows_to_sources() -> None:
    entity = RetrievedGraphEntity(
        "ent-1",
        "azure",
        "Azure",
        "service",
        "one two three four five six seven",
        3,
        "vector",
        (),
        0.9,
    )
    relation = RetrievedGraphRelation(
        "rel-1",
        "azure",
        "oauth",
        ("supports",),
        "alpha beta gamma delta epsilon zeta",
        2,
        5,
        "expanded",
        ("ent-1",),
        0.9,
    )
    context = RetrievedContext(
        AuthoritativeChunk(
            "doc", "chunk-1", 0, "source words continue into unused graph allowance", "guide.md"
        ),
        ("entity",),
        ("ent-1", "rel-1"),
        {"entity": 0.9},
    )
    result = ContextBudgeter(
        tokenizer=Words(),
        server_max_input_tokens=30,
        reserved_answer_tokens=2,
        entity_max_tokens=4,
        relation_max_tokens=4,
    ).build(
        question="what",
        contexts=(context,),
        entities=(entity,),
        relations=(relation,),
    )

    entity_text = result.prompt.split("Entities:\n", 1)[1].split("Relations:\n", 1)[0]
    relation_text = result.prompt.split("Relations:\n", 1)[1].split("Sources:\n", 1)[0]
    entity_payload = json.loads(entity_text)
    relation_payload = json.loads(relation_text)
    assert entity_payload["entity_id"] == "ent-1"
    assert relation_payload["relation_id"] == "rel-1"
    assert result.entities[0].description == entity_payload["description"]
    assert result.relations[0].description == relation_payload["description"]
    assert Words().count(entity_text) <= 4
    assert Words().count(relation_text) <= 4
    assert result.contexts == (context,)
    assert result.input_tokens <= result.budget == 28

