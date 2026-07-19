"""Keyword parsing and route fusion tests have no provider dependency."""

from backend.retrievers.graph_retrieval import (
    RouteCandidate,
    parse_keyword_groups,
    round_robin_fuse,
)


def test_keyword_parser_strips_think_fence_normalizes_and_deduplicates() -> None:
    groups = parse_keyword_groups(
        '<think>hidden</think>```json\n{"low_level_keywords":"Azure, OAuth; azure",'
        '"high_level_keywords":["Cloud security", 4, "Authentication"]}\n```'
    )
    assert groups.low_level == ("Azure", "OAuth")
    assert groups.high_level == ("Cloud security", "Authentication")


def test_unknown_or_empty_keyword_payload_is_unusable() -> None:
    assert not parse_keyword_groups('{"unexpected": ["value"]}').usable
    assert not parse_keyword_groups("not-json").usable


def test_round_robin_fusion_preserves_all_paths_without_adding_scores() -> None:
    fused = round_robin_fuse(
        {
            "direct": [
                RouteCandidate("chunk-a", "direct", 0.8),
                RouteCandidate("chunk-b", "direct", 0.7),
            ],
            "entity": [RouteCandidate("chunk-a", "entity", 0.9, "ent-1")],
            "relation": [RouteCandidate("chunk-b", "relation", 0.6, "rel-1")],
        },
        limit=2,
    )
    assert [candidate.chunk_id for candidate in fused] == ["chunk-a", "chunk-b"]
    assert fused[0].retrieval_paths == ["direct", "entity"]
    assert fused[0].route_scores == {"direct": 0.8, "entity": 0.9}
    assert fused[1].matched_logical_ids == ["rel-1"]

