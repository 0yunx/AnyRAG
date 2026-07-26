"""Keyword parsing, active vector refill, and score-safe route fusion."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
import json
from importlib import import_module
import re
from typing import Literal

from backend.persistence.graph_repository import AsyncGraphRepository, PointerDomain
from backend.vector_store.contracts import AsyncVectorStore, VectorKind, VectorSearchResult

RetrievalRoute = Literal["direct", "entity", "relation"]
GraphOrigin = Literal["vector", "expanded"]
_THINK_BLOCK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_FENCE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL | re.IGNORECASE)
_SPLIT_KEYWORDS = re.compile(r"[,;；，\n]+")


@dataclass(frozen=True)
class KeywordGroups:
    low_level: tuple[str, ...] = ()
    high_level: tuple[str, ...] = ()

    @property
    def usable(self) -> bool:
        return bool(self.low_level or self.high_level)


@dataclass(frozen=True)
class GraphMatch:
    route: Literal["entity", "relation"]
    kind: Literal["entity", "relation"]
    logical_id: str
    origin: GraphOrigin
    expanded_from: str | None = None
    vector_score: float | None = None


@dataclass(frozen=True)
class RouteCandidate:
    chunk_id: str
    route: RetrievalRoute
    score: float
    logical_id: str | None = None
    graph_matches: tuple[GraphMatch, ...] = ()
    selection_score: float | None = None
    rank: int = 0
    occurrence_count: int = 1


@dataclass
class FusedCandidate:
    chunk_id: str
    retrieval_paths: list[RetrievalRoute] = field(default_factory=list)
    matched_logical_ids: list[str] = field(default_factory=list)
    route_scores: dict[RetrievalRoute, float] = field(default_factory=dict)
    graph_matches: list[GraphMatch] = field(default_factory=list)
    selection_scores: dict[RetrievalRoute, float] = field(default_factory=dict)
    route_ranks: dict[RetrievalRoute, int] = field(default_factory=dict)
    occurrence_count: int = 0


def _normalized_keywords(value: object, *, limit: int) -> tuple[str, ...]:
    if isinstance(value, str):
        raw_values = _SPLIT_KEYWORDS.split(value)
    elif isinstance(value, list):
        raw_values = [item for item in value if isinstance(item, str)]
    else:
        return ()
    seen: set[str] = set()
    normalized: list[str] = []
    for raw in raw_values:
        item = " ".join(raw.strip().split())
        key = item.casefold()
        if item and key not in seen:
            seen.add(key)
            normalized.append(item)
        if len(normalized) >= limit:
            break
    return tuple(normalized)


def parse_keyword_groups(raw: str, *, limit_per_group: int = 20) -> KeywordGroups:
    """Parse one provider response with exactly one optional json-repair pass."""
    cleaned = _THINK_BLOCK.sub("", raw).strip()
    fence = _FENCE.fullmatch(cleaned)
    if fence:
        cleaned = fence.group(1).strip()
    try:
        payload = json.loads(cleaned)
    except json.JSONDecodeError:
        try:
            repair_json = getattr(import_module("json_repair"), "repair_json")
            repaired = repair_json(cleaned)
            payload = json.loads(repaired)
        except (AttributeError, ImportError, json.JSONDecodeError, TypeError, ValueError):
            return KeywordGroups()
    if not isinstance(payload, Mapping):
        return KeywordGroups()
    low = _normalized_keywords(
        payload.get("low_level_keywords", payload.get("low_level")),
        limit=limit_per_group,
    )
    high = _normalized_keywords(
        payload.get("high_level_keywords", payload.get("high_level")),
        limit=limit_per_group,
    )
    return KeywordGroups(low_level=low, high_level=high)


async def search_active_vectors(
    *,
    store: AsyncVectorStore,
    repository: AsyncGraphRepository,
    kind: VectorKind,
    query_embedding: Sequence[float],
    workspace_id: str,
    top_k: int,
    initial_candidates: int | None = None,
    candidate_cap: int = 100,
    record_ids: Sequence[str] | None = None,
    pointer_domain: PointerDomain | None = None,
) -> tuple[VectorSearchResult, ...]:
    """Refill after SQL pointer validation without recomputing the query embedding."""
    if record_ids is not None and not record_ids:
        return ()
    requested = min(candidate_cap, max(top_k, initial_candidates or top_k * 2))
    accepted: list[VectorSearchResult] = []
    seen: set[str] = set()
    while True:
        if record_ids is None:
            coarse = await store.search(
                query_embedding=query_embedding, workspace_id=workspace_id, top_k=requested
            )
        else:
            coarse = await store.search_subset(
                query_embedding=query_embedding,
                workspace_id=workspace_id,
                record_ids=record_ids,
                top_k=requested,
            )
        active_ids = await repository.active_physical_ids(
            kind=kind,
            physical_ids=[candidate.physical_id for candidate in coarse],
            pointer_domain=(
                pointer_domain
                or (
                    "source"
                    if store.identity.schema_version == "source-vector-v1"
                    else "both"
                )
            ),
        )
        for candidate in coarse:
            if candidate.physical_id in active_ids and candidate.record_id not in seen:
                seen.add(candidate.record_id)
                accepted.append(candidate)
                if len(accepted) == top_k:
                    return tuple(accepted)
        if requested >= candidate_cap or len(coarse) < requested:
            return tuple(accepted)
        requested = min(candidate_cap, requested * 2)


def round_robin_fuse(
    routes: Mapping[RetrievalRoute, Sequence[RouteCandidate]],
    *,
    limit: int,
) -> tuple[FusedCandidate, ...]:
    """Interleave routes and merge attribution without adding incomparable scores."""
    ordered_routes: tuple[RetrievalRoute, ...] = ("direct", "entity", "relation")
    fused: dict[str, FusedCandidate] = {}
    output: list[FusedCandidate] = []
    max_length = max((len(routes.get(route, ())) for route in ordered_routes), default=0)
    for index in range(max_length):
        for route in ordered_routes:
            values = routes.get(route, ())
            if index >= len(values):
                continue
            candidate = values[index]
            current = fused.get(candidate.chunk_id)
            if current is None:
                if len(output) >= limit:
                    continue
                current = FusedCandidate(chunk_id=candidate.chunk_id)
                fused[candidate.chunk_id] = current
                output.append(current)
            current.occurrence_count += candidate.occurrence_count
            if route not in current.retrieval_paths:
                current.retrieval_paths.append(route)
            if candidate.rank > 0:
                current.route_ranks[route] = min(
                    candidate.rank, current.route_ranks.get(route, candidate.rank)
                )
            current.route_scores[route] = max(
                candidate.score, current.route_scores.get(route, candidate.score)
            )
            if candidate.selection_score is not None:
                current.selection_scores[route] = max(
                    candidate.selection_score,
                    current.selection_scores.get(route, candidate.selection_score),
                )
            if candidate.logical_id and candidate.logical_id not in current.matched_logical_ids:
                current.matched_logical_ids.append(candidate.logical_id)
            for match in candidate.graph_matches:
                if match.logical_id not in current.matched_logical_ids:
                    current.matched_logical_ids.append(match.logical_id)
                if match not in current.graph_matches:
                    current.graph_matches.append(match)
    return tuple(output)
