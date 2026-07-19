"""Async direct/entity/relation retrieval with SQL-authoritative source resolution."""

import asyncio
from dataclasses import dataclass
from typing import Literal, Protocol

from backend.embeddings.openai_compatible import AsyncEmbeddingClient
from backend.persistence.graph_repository import AsyncGraphRepository, AuthoritativeChunk
from backend.retrievers.graph_retrieval import (
    FusedCandidate,
    KeywordGroups,
    RetrievalRoute,
    RouteCandidate,
    parse_keyword_groups,
    round_robin_fuse,
    search_active_vectors,
)
from backend.vector_store.contracts import AsyncVectorStore

RetrievalMode = Literal["direct", "entity", "relation", "mix"]


class KeywordModel(Protocol):
    async def extract_keywords(self, question: str) -> str: ...


class RetrievalRouteUnavailableError(RuntimeError):
    """Raised when an explicitly requested vector route cannot run."""


@dataclass(frozen=True)
class RetrievedContext:
    chunk: AuthoritativeChunk
    retrieval_paths: tuple[RetrievalRoute, ...]
    matched_logical_ids: tuple[str, ...]
    route_scores: dict[RetrievalRoute, float]


@dataclass(frozen=True)
class RetrievalDiagnostics:
    requested_mode: RetrievalMode
    effective_routes: tuple[RetrievalRoute, ...]
    keywords: KeywordGroups
    degraded: bool
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class MixedRetrievalResult:
    contexts: tuple[RetrievedContext, ...]
    diagnostics: RetrievalDiagnostics


@dataclass(frozen=True)
class RetrievalSettings:
    candidate_top_k: int = 20
    oversample_factor: int = 2
    candidate_cap: int = 100
    chunk_score_threshold: float | None = None
    entity_score_threshold: float | None = None
    relation_score_threshold: float | None = None


class MixedRetriever:
    def __init__(
        self,
        *,
        repository: AsyncGraphRepository,
        chunk_store: AsyncVectorStore,
        entity_store: AsyncVectorStore,
        relation_store: AsyncVectorStore,
        embedding: AsyncEmbeddingClient,
        keyword_model: KeywordModel,
        settings: RetrievalSettings = RetrievalSettings(),
    ) -> None:
        self._repository = repository
        self._stores = {
            "direct": chunk_store,
            "entity": entity_store,
            "relation": relation_store,
        }
        self._embedding = embedding
        self._keyword_model = keyword_model
        self._settings = settings

    async def retrieve(
        self, *, question: str, mode: RetrievalMode = "mix"
    ) -> MixedRetrievalResult:
        if not question.strip():
            raise ValueError("Retrieval question must not be blank.")
        keywords = KeywordGroups()
        reasons: list[str] = []
        requested_routes: list[RetrievalRoute] = []
        if mode == "direct":
            requested_routes = ["direct"]
        else:
            try:
                keywords = parse_keyword_groups(
                    await self._keyword_model.extract_keywords(question)
                )
            except Exception as error:
                reasons.append(f"keyword_model:{type(error).__name__}")
            if mode in {"entity", "mix"} and keywords.low_level:
                requested_routes.append("entity")
            if mode in {"relation", "mix"} and keywords.high_level:
                requested_routes.append("relation")
            if mode == "mix":
                requested_routes.insert(0, "direct")
            if not requested_routes:
                if mode in {"entity", "relation"}:
                    raise RetrievalRouteUnavailableError(
                        f"The requested {mode} retrieval route has no usable keywords."
                    )
                requested_routes = ["direct"]
                reasons.append("keyword_routes_unavailable")

        texts: list[str] = []
        route_text_indexes: dict[RetrievalRoute, int] = {}
        for route, value in (
            ("entity", " ".join(keywords.low_level)),
            ("relation", " ".join(keywords.high_level)),
            ("direct", question),
        ):
            if route in requested_routes:
                route_text_indexes[route] = len(texts)
                texts.append(value)
        vectors = tuple(await self._embedding.embed_texts(texts=texts))
        if len(vectors) != len(texts):
            raise RetrievalRouteUnavailableError(
                "Embedding response count does not match retrieval routes."
            )

        async def search(route: RetrievalRoute) -> tuple[RouteCandidate, ...]:
            kind = "chunk" if route == "direct" else route
            results = await search_active_vectors(
                store=self._stores[route],
                repository=self._repository,
                kind=kind,
                query_embedding=vectors[route_text_indexes[route]],
                workspace_id=self._repository.workspace_id,
                top_k=self._settings.candidate_top_k,
                initial_candidates=(
                    self._settings.candidate_top_k * self._settings.oversample_factor
                ),
                candidate_cap=self._settings.candidate_cap,
            )
            threshold = {
                "direct": self._settings.chunk_score_threshold,
                "entity": self._settings.entity_score_threshold,
                "relation": self._settings.relation_score_threshold,
            }[route]
            filtered = [
                result for result in results if threshold is None or result.score >= threshold
            ]
            if route == "direct":
                return tuple(
                    RouteCandidate(result.record_id, route, result.score)
                    for result in filtered
                )
            source_ids = await self._repository.source_chunk_ids(
                kind=route,
                logical_ids=[result.record_id for result in filtered],
            )
            return tuple(
                RouteCandidate(chunk_id, route, result.score, result.record_id)
                for result in filtered
                for chunk_id in source_ids.get(result.record_id, ())
            )

        searched = await asyncio.gather(
            *(search(route) for route in requested_routes), return_exceptions=True
        )
        route_candidates: dict[RetrievalRoute, tuple[RouteCandidate, ...]] = {}
        effective_routes: list[RetrievalRoute] = []
        for route, result in zip(requested_routes, searched, strict=True):
            if isinstance(result, BaseException):
                if mode != "mix" or route == "direct":
                    raise RetrievalRouteUnavailableError(
                        f"The requested {route} retrieval route is unavailable."
                    ) from result
                reasons.append(f"{route}:{type(result).__name__}")
                continue
            route_candidates[route] = result
            effective_routes.append(route)
        fused = round_robin_fuse(
            route_candidates, limit=self._settings.candidate_top_k
        )
        chunks = await self._repository.get_active_chunks(
            [candidate.chunk_id for candidate in fused]
        )
        chunks_by_id = {chunk.chunk_id: chunk for chunk in chunks}
        contexts = tuple(
            self._context(candidate, chunks_by_id[candidate.chunk_id])
            for candidate in fused
            if candidate.chunk_id in chunks_by_id
        )
        return MixedRetrievalResult(
            contexts=contexts,
            diagnostics=RetrievalDiagnostics(
                requested_mode=mode,
                effective_routes=tuple(effective_routes),
                keywords=keywords,
                degraded=bool(reasons),
                reasons=tuple(reasons),
            ),
        )

    @staticmethod
    def _context(candidate: FusedCandidate, chunk: AuthoritativeChunk) -> RetrievedContext:
        return RetrievedContext(
            chunk=chunk,
            retrieval_paths=tuple(candidate.retrieval_paths),
            matched_logical_ids=tuple(candidate.matched_logical_ids),
            route_scores=dict(candidate.route_scores),
        )
