"""Pure graph identity tests require no provider or storage dependency."""

import pytest

from backend.core.graph import (
    GraphValidationError,
    canonical_relation_endpoints,
    entity_logical_id,
    normalize_display_name,
    normalize_entity_key,
    normalize_keywords,
    relation_logical_id,
)


def test_entity_identity_is_nfkc_whitespace_and_case_insensitive() -> None:
    assert normalize_display_name("  Ａzure\n Cloud  ") == "Azure Cloud"
    assert normalize_entity_key("  Ａzure\n Cloud  ") == "azure cloud"
    assert entity_logical_id("Azure Cloud") == entity_logical_id("  azure   cloud ")


def test_relations_are_undirected_and_keywords_are_deterministic() -> None:
    assert canonical_relation_endpoints("Beta", "Alpha") == ("alpha", "beta")
    assert relation_logical_id("Alpha", "Beta") == relation_logical_id("beta", "ALPHA")
    assert normalize_keywords([" OAuth ", "认证", "OAuth", " login "]) == (
        "login",
        "OAuth",
        "认证",
    )


def test_blank_entities_and_self_relations_are_rejected() -> None:
    with pytest.raises(GraphValidationError):
        entity_logical_id("  ")
    with pytest.raises(GraphValidationError):
        relation_logical_id("Azure", " azure ")

