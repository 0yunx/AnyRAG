"""Async direct/entity/relation retrieval with SQL-authoritative source resolution."""

import asyncio
from dataclasses import asdict, dataclass, field
from typing import Literal, Mapping, Protocol, Sequence, cast

from backend.embeddings.contracts import (
    AsyncDenseEmbeddingClient,
    AsyncEmbeddingRuntime,
    SparseEmbedding,
)
from backend.persistence.graph_repository import (
    ActiveGraphEntity,
    ActiveGraphRelation,
    AsyncGraphRepository,
    AuthoritativeChunk,
)
from backend.retrievers.graph_retrieval import (
    FusedCandidate,
    GraphMatch,
    KeywordGroups,
    RetrievalRoute,
    RouteCandidate,
    parse_keyword_groups,
    round_robin_fuse,
    search_active_vectors,
    search_active_sparse_vectors,
    weighted_rrf,
)
from backend.retrievers.bm25_scorer import (
    AsyncBm25Scorer,
    Bm25TokenizerUnavailable,
)
from backend.vector_store.contracts import (
    AsyncHybridVectorStore,
    AsyncVectorStore,
    VectorSearchResult,
)

RetrievalMode = Literal["direct", "entity", "relation", "mix"]
DirectRetrievalMethod = Literal["hybrid", "dense", "sparse"]


class KeywordModel(Protocol):
    async def extract_keywords(self, question: str) -> str: ...


class RetrievalCache(Protocol):
    async def get(
        self,
        *,
        workspace_id: str,
        question: str,
        mode: RetrievalMode,
        parameters: Mapping[str, object],
        embedding_model: str,
        keyword_model: str,
        index_version: int,
    ) -> "MixedRetrievalResult | None": ...

    async def put(
        self,
        result: "MixedRetrievalResult",
        *,
        workspace_id: str,
        question: str,
        mode: RetrievalMode,
        parameters: Mapping[str, object],
        embedding_model: str,
        keyword_model: str,
        index_version: int,
    ) -> None: ...


class RetrievalRouteUnavailableError(RuntimeError):
    """Raised when an explicitly requested vector route cannot run."""


@dataclass(frozen=True)
class RetrievedContext:
    chunk: AuthoritativeChunk
    retrieval_paths: tuple[RetrievalRoute, ...]
    matched_logical_ids: tuple[str, ...]
    route_scores: dict[RetrievalRoute, float]
    graph_matches: tuple[GraphMatch, ...] = ()
    pre_rerank_rank: int = 0
    duplicate_occurrences: int = 1
    route_ranks: dict[RetrievalRoute, int] = field(default_factory=dict)


@dataclass(frozen=True)
class RetrievedGraphEntity:
    entity_id: str
    normalized_name: str
    display_name: str
    entity_type: str | None
    description: str
    degree: int
    origin: Literal["vector", "expanded"]
    expanded_from: tuple[str, ...] = ()
    vector_score: float | None = None


@dataclass(frozen=True)
class RetrievedGraphRelation:
    relation_id: str
    canonical_source: str
    canonical_target: str
    keywords: tuple[str, ...]
    description: str
    weight: int
    endpoint_degree: int
    origin: Literal["vector", "expanded"]
    expanded_from: tuple[str, ...] = ()
    vector_score: float | None = None


@dataclass(frozen=True)
class RetrievalDiagnostics:
    requested_mode: RetrievalMode
    effective_routes: tuple[RetrievalRoute, ...]
    keywords: KeywordGroups
    degraded: bool
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class RawVectorRecall:
    route: RetrievalRoute
    record_id: str
    rank: int
    score: float
    source_chunk_ids: tuple[str, ...]
    method: Literal["dense", "sparse"] = "dense"
    rrf_contribution: float | None = None


@dataclass(frozen=True)
class MixedRetrievalResult:
    contexts: tuple[RetrievedContext, ...]
    diagnostics: RetrievalDiagnostics
    raw_candidates: tuple[RouteCandidate, ...] = ()
    vector_recall: tuple[RawVectorRecall, ...] = ()
    entities: tuple[RetrievedGraphEntity, ...] = ()
    relations: tuple[RetrievedGraphRelation, ...] = ()


@dataclass(frozen=True)
class RetrievalSettings:
    candidate_top_k: int = 20
    oversample_factor: int = 2
    candidate_cap: int = 100
    chunk_score_threshold: float | None = None
    entity_score_threshold: float | None = None
    relation_score_threshold: float | None = None
    graph_aware_enabled: bool = True
    related_chunk_selection: Literal["VECTOR", "WEIGHT"] = "VECTOR"
    sparse_enabled: bool = False
    sparse_candidate_top_k: int = 20
    rrf_k: int = 60
    dense_weight: float = 1.0
    sparse_weight: float = 1.0
    sparse_backend: Literal["bge_m3", "bm25"] = "bge_m3"


@dataclass
class _GraphBucket:
    kind: Literal["entity", "relation"]
    logical_id: str
    matches: list[GraphMatch] = field(default_factory=list)
    chunk_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class _RouteSearchResult:
    candidates: tuple[RouteCandidate, ...]
    vector_recall: tuple[RawVectorRecall, ...] = ()
    entities: tuple[RetrievedGraphEntity, ...] = ()
    relations: tuple[RetrievedGraphRelation, ...] = ()
    reasons: tuple[str, ...] = ()


class MixedRetriever:
    def __init__(
        self,
        *,
        repository: AsyncGraphRepository,
        chunk_store: AsyncVectorStore,
        entity_store: AsyncVectorStore,
        relation_store: AsyncVectorStore,
        embedding: AsyncDenseEmbeddingClient,
        keyword_model: KeywordModel,
        embedding_runtime: AsyncEmbeddingRuntime | None = None,
        settings: RetrievalSettings = RetrievalSettings(),
        cache: RetrievalCache | None = None,
        embedding_model: str = "unknown",
        keyword_model_name: str = "unknown",
        bm25_scorer: AsyncBm25Scorer | None = None,
    ) -> None:
        self._repository = repository
        self._stores = {
            "direct": chunk_store,
            "entity": entity_store,
            "relation": relation_store,
        }
        self._embedding = embedding
        self._embedding_runtime = embedding_runtime
        self._keyword_model = keyword_model
        self._bm25_scorer = bm25_scorer
        self._settings = settings
        self._cache = cache
        self._embedding_model = embedding_model
        self._keyword_model_name = keyword_model_name

    async def retrieve(
        self,
        *,
        question: str,
        mode: RetrievalMode = "mix",
        candidate_top_k: int | None = None,
        direct_method: DirectRetrievalMethod = "hybrid",
    ) -> MixedRetrievalResult:
        if not question.strip():
            raise ValueError("Retrieval question must not be blank.")
        effective_candidate_top_k = candidate_top_k or self._settings.candidate_top_k
        if not 1 <= effective_candidate_top_k <= self._settings.candidate_top_k:
            raise ValueError("candidate_top_k exceeds the configured retrieval limit.")
        cache_index_version: int | None = None
        cache_parameters: dict[str, object] | None = None
        if self._cache is not None:
            cache_index_version = await self._repository.retrieval_cache_version()
            cache_parameters = {
                **asdict(self._settings),
                "effective_candidate_top_k": effective_candidate_top_k,
                "direct_method": direct_method,
            }
            cached = await self._cache.get(
                workspace_id=self._repository.workspace_id,
                question=question,
                mode=mode,
                parameters=cache_parameters,
                embedding_model=self._embedding_model,
                keyword_model=self._keyword_model_name,
                index_version=cache_index_version,
            )
            if cached is not None:
                return cached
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
        route_values: tuple[tuple[RetrievalRoute, str], ...] = (
            ("entity", " ".join(keywords.low_level)),
            ("relation", " ".join(keywords.high_level)),
            ("direct", question),
        )
        for route, value in route_values:
            needs_question_vector = (
                route == "direct"
                and self._settings.graph_aware_enabled
                and any(item in {"entity", "relation"} for item in requested_routes)
            )
            if route in requested_routes or needs_question_vector:
                route_text_indexes[route] = len(texts)
                texts.append(value)
        direct_sparse: SparseEmbedding | None = None
        vectors: tuple[Sequence[float], ...]
        if self._embedding_runtime is not None:
            encoded = await self._embedding_runtime.encode(
                texts=texts,
                include_sparse=(
                    self._settings.sparse_enabled
                    and self._settings.sparse_backend == "bge_m3"
                    and "direct" in requested_routes
                    and direct_method != "dense"
                ),
            )
            vectors = tuple(item.dense for item in encoded)
            if (
                self._settings.sparse_enabled
                and self._settings.sparse_backend == "bge_m3"
                and "direct" in requested_routes
                and direct_method != "dense"
            ):
                direct_sparse = encoded[route_text_indexes["direct"]].sparse
                if direct_sparse is None:
                    raise RetrievalRouteUnavailableError(
                        "Local BGE-M3 did not return a direct Sparse query vector."
                    )
        else:
            vectors = tuple(await self._embedding.embed_texts(texts=texts))
        if len(vectors) != len(texts):
            raise RetrievalRouteUnavailableError(
                "Embedding response count does not match retrieval routes."
            )

        async def search(route: RetrievalRoute) -> _RouteSearchResult:
            kind = "chunk" if route == "direct" else route
            if (
                route == "direct"
                and direct_method == "sparse"
                and not self._settings.sparse_enabled
            ):
                raise RetrievalRouteUnavailableError(
                    "The direct Sparse retrieval method is disabled."
                )
            if route == "direct" and self._settings.sparse_enabled and direct_method != "dense":
                if self._settings.sparse_backend == "bge_m3" and direct_sparse is None:
                    raise RetrievalRouteUnavailableError(
                        "The direct Sparse query vector is unavailable."
                    )
                return await self._direct_hybrid_route(
                    dense_embedding=vectors[route_text_indexes[route]],
                    sparse_embedding=direct_sparse,
                    query_text=question,
                    candidate_top_k=effective_candidate_top_k,
                    method=direct_method,
                )
            results = await search_active_vectors(
                store=self._stores[route],
                repository=self._repository,
                kind=kind,
                query_embedding=vectors[route_text_indexes[route]],
                workspace_id=self._repository.workspace_id,
                top_k=effective_candidate_top_k,
                initial_candidates=(effective_candidate_top_k * self._settings.oversample_factor),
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
                return _RouteSearchResult(
                    tuple(
                        RouteCandidate(
                            result.record_id,
                            route,
                            result.score,
                            rank=index,
                        )
                        for index, result in enumerate(filtered, start=1)
                    ),
                    vector_recall=tuple(
                        RawVectorRecall(
                            route,
                            result.record_id,
                            index,
                            result.score,
                            (result.record_id,),
                        )
                        for index, result in enumerate(filtered, start=1)
                    ),
                )
            if self._settings.graph_aware_enabled:
                return await self._graph_route(
                    route=route,
                    vector_results=filtered,
                    question_embedding=vectors[route_text_indexes["direct"]],
                    candidate_top_k=effective_candidate_top_k,
                )
            source_ids = await self._repository.source_chunk_ids(
                kind=route,
                logical_ids=[result.record_id for result in filtered],
            )
            return _RouteSearchResult(
                tuple(
                    RouteCandidate(
                        chunk_id,
                        route,
                        result.score,
                        result.record_id,
                        rank=index,
                    )
                    for index, result in enumerate(filtered, start=1)
                    for chunk_id in source_ids.get(result.record_id, ())
                ),
                vector_recall=tuple(
                    RawVectorRecall(
                        route,
                        result.record_id,
                        index,
                        result.score,
                        tuple(source_ids.get(result.record_id, ())),
                    )
                    for index, result in enumerate(filtered, start=1)
                ),
            )

        searched = await asyncio.gather(
            *(search(route) for route in requested_routes), return_exceptions=True
        )
        route_candidates: dict[RetrievalRoute, tuple[RouteCandidate, ...]] = {}
        effective_routes: list[RetrievalRoute] = []
        route_entities: list[RetrievedGraphEntity] = []
        route_relations: list[RetrievedGraphRelation] = []
        raw_vector_recall: list[RawVectorRecall] = []
        for route, result in zip(requested_routes, searched, strict=True):
            if isinstance(result, BaseException):
                if mode != "mix" or route == "direct":
                    raise RetrievalRouteUnavailableError(
                        f"The requested {route} retrieval route is unavailable."
                    ) from result
                reasons.append(f"{route}:{type(result).__name__}")
                continue
            route_candidates[route] = result.candidates
            raw_vector_recall.extend(result.vector_recall)
            route_entities.extend(result.entities)
            route_relations.extend(result.relations)
            reasons.extend(result.reasons)
            effective_routes.append(route)
        fused = round_robin_fuse(route_candidates, limit=effective_candidate_top_k)
        chunks = await self._repository.get_active_chunks(
            [candidate.chunk_id for candidate in fused]
        )
        chunks_by_id = {chunk.chunk_id: chunk for chunk in chunks}
        contexts = tuple(
            self._context(candidate, chunks_by_id[candidate.chunk_id], rank=index)
            for index, candidate in enumerate(fused, start=1)
            if candidate.chunk_id in chunks_by_id
        )
        missing_chunks = len(fused) - len(contexts)
        if missing_chunks:
            reasons.append(f"active_chunks_missing:{missing_chunks}")
        if mode in {"entity", "relation"} and not contexts:
            raise RetrievalRouteUnavailableError(
                f"The requested {mode} retrieval route has no active source chunks."
            )
        retrieval_result = MixedRetrievalResult(
            contexts=contexts,
            diagnostics=RetrievalDiagnostics(
                requested_mode=mode,
                effective_routes=tuple(effective_routes),
                keywords=keywords,
                degraded=bool(reasons),
                reasons=tuple(reasons),
            ),
            raw_candidates=tuple(
                candidate
                for route in ("direct", "entity", "relation")
                for candidate in route_candidates.get(route, ())
            ),
            vector_recall=tuple(raw_vector_recall),
            entities=self._merge_entities(route_entities),
            relations=self._merge_relations(route_relations),
        )
        if (
            self._cache is not None
            and cache_parameters is not None
            and cache_index_version is not None
            and not retrieval_result.diagnostics.degraded
        ):
            await self._cache.put(
                retrieval_result,
                workspace_id=self._repository.workspace_id,
                question=question,
                mode=mode,
                parameters=cache_parameters,
                embedding_model=self._embedding_model,
                keyword_model=self._keyword_model_name,
                index_version=cache_index_version,
            )
        return retrieval_result

    async def _direct_hybrid_route(
        self,
        *,
        dense_embedding: Sequence[float],
        sparse_embedding: SparseEmbedding | None,
        query_text: str,
        candidate_top_k: int,
        method: DirectRetrievalMethod = "hybrid",
    ) -> _RouteSearchResult:
        async def search_dense() -> Sequence[VectorSearchResult]:
            return await search_active_vectors(
                store=self._stores["direct"],
                repository=self._repository,
                kind="chunk",
                query_embedding=dense_embedding,
                workspace_id=self._repository.workspace_id,
                top_k=candidate_top_k,
                initial_candidates=candidate_top_k * self._settings.oversample_factor,
                candidate_cap=self._settings.candidate_cap,
            )

        async def search_sparse() -> Sequence[VectorSearchResult]:
            top_k = min(
                self._settings.sparse_candidate_top_k,
                self._settings.candidate_cap,
            )
            if self._settings.sparse_backend == "bm25":
                if self._bm25_scorer is None:
                    raise Bm25TokenizerUnavailable("The bm25 sparse backend is not configured.")
                return await self._bm25_scorer.search(query_text=query_text, top_k=top_k)
            assert sparse_embedding is not None
            return await search_active_sparse_vectors(
                store=cast(AsyncHybridVectorStore, self._stores["direct"]),
                repository=self._repository,
                query_embedding=sparse_embedding,
                workspace_id=self._repository.workspace_id,
                top_k=top_k,
                initial_candidates=(
                    self._settings.sparse_candidate_top_k * self._settings.oversample_factor
                ),
                candidate_cap=self._settings.candidate_cap,
            )

        reasons: list[str] = []
        if method == "dense":
            dense = tuple(await search_dense())
            sparse: tuple[VectorSearchResult, ...] = ()
        elif method == "sparse":
            dense = ()
            try:
                sparse = tuple(await search_sparse())
            except Bm25TokenizerUnavailable:
                reasons.append("direct_bm25_tokenizer_unavailable")
                sparse = ()
        else:
            dense_result, sparse_result = await asyncio.gather(
                search_dense(), search_sparse(), return_exceptions=True
            )
            if isinstance(dense_result, BaseException) and isinstance(sparse_result, BaseException):
                raise RetrievalRouteUnavailableError(
                    "Both direct Dense and Sparse recall are unavailable."
                ) from dense_result
            if isinstance(dense_result, BaseException):
                reasons.append("direct_dense_unavailable")
                dense = ()
            else:
                dense = tuple(dense_result)
            if isinstance(sparse_result, BaseException):
                if isinstance(sparse_result, Bm25TokenizerUnavailable):
                    reasons.append("direct_bm25_tokenizer_unavailable")
                else:
                    reasons.append("direct_sparse_unavailable")
                sparse = ()
            else:
                sparse = tuple(sparse_result)
        threshold = self._settings.chunk_score_threshold
        if threshold is not None:
            dense = tuple(item for item in dense if item.score >= threshold)
        fused = weighted_rrf(
            dense,
            sparse,
            k=self._settings.rrf_k,
            dense_weight=self._settings.dense_weight,
            sparse_weight=self._settings.sparse_weight,
            limit=candidate_top_k,
        )
        dense_by_id = {item.record_id: item for item in fused}
        recalls = [
            RawVectorRecall(
                "direct",
                result.record_id,
                rank,
                result.score,
                (result.record_id,),
                "dense",
                (
                    dense_by_id[result.record_id].dense_contribution
                    if result.record_id in dense_by_id
                    else self._settings.dense_weight / (self._settings.rrf_k + rank)
                ),
            )
            for rank, result in enumerate(dense, start=1)
        ]
        recalls.extend(
            RawVectorRecall(
                "direct",
                result.record_id,
                rank,
                result.score,
                (result.record_id,),
                "sparse",
                (
                    dense_by_id[result.record_id].sparse_contribution
                    if result.record_id in dense_by_id
                    else self._settings.sparse_weight / (self._settings.rrf_k + rank)
                ),
            )
            for rank, result in enumerate(sparse, start=1)
        )
        return _RouteSearchResult(
            candidates=tuple(
                RouteCandidate(
                    item.record_id,
                    "direct",
                    item.score,
                    rank=rank,
                    occurrence_count=item.occurrence_count,
                )
                for rank, item in enumerate(fused, start=1)
            ),
            vector_recall=tuple(recalls),
            reasons=tuple(reasons),
        )

    async def _graph_route(
        self,
        *,
        route: Literal["entity", "relation"],
        vector_results: Sequence[VectorSearchResult],
        question_embedding: Sequence[float],
        candidate_top_k: int,
    ) -> _RouteSearchResult:
        if not vector_results:
            return _RouteSearchResult(())
        seed_scores = {result.record_id: result.score for result in vector_results}
        neighborhood = await self._repository.graph_neighborhood(
            entity_ids=tuple(seed_scores) if route == "entity" else (),
            relation_ids=tuple(seed_scores) if route == "relation" else (),
        )
        missing_ids = (
            neighborhood.missing_entity_ids
            if route == "entity"
            else neighborhood.missing_relation_ids
        )
        reasons = [f"{route}:missing_graph_records:{len(missing_ids)}"] if missing_ids else []
        if route == "entity" and not neighborhood.seed_entities:
            raise RetrievalRouteUnavailableError(
                "The entity retrieval route has no active graph records."
            )
        if route == "relation" and not neighborhood.seed_relations:
            raise RetrievalRouteUnavailableError(
                "The relation retrieval route has no active graph records."
            )

        buckets: list[_GraphBucket] = []
        buckets_by_key: dict[tuple[str, str], _GraphBucket] = {}

        def add_bucket(match: GraphMatch) -> None:
            key = (match.kind, match.logical_id)
            bucket = buckets_by_key.get(key)
            if bucket is None:
                bucket = _GraphBucket(kind=match.kind, logical_id=match.logical_id)
                buckets_by_key[key] = bucket
                buckets.append(bucket)
            if match not in bucket.matches:
                bucket.matches.append(match)

        entities: list[RetrievedGraphEntity] = []
        relations: list[RetrievedGraphRelation] = []
        cap = candidate_top_k
        if route == "entity":
            expanded_relation_ids: set[str] = set()
            for entity in neighborhood.seed_entities:
                score = seed_scores[entity.entity_id]
                add_bucket(GraphMatch("entity", "entity", entity.entity_id, "vector", None, score))
                entities.append(self._entity(entity, origin="vector", vector_score=score))
                for relation in neighborhood.incident_relations.get(entity.entity_id, ()):
                    if relation.relation_id not in expanded_relation_ids:
                        if len(expanded_relation_ids) >= cap:
                            continue
                        expanded_relation_ids.add(relation.relation_id)
                    match = GraphMatch(
                        "entity",
                        "relation",
                        relation.relation_id,
                        "expanded",
                        entity.entity_id,
                        score,
                    )
                    add_bucket(match)
                    relations.append(
                        self._relation(
                            relation,
                            origin="expanded",
                            expanded_from=(entity.entity_id,),
                            vector_score=score,
                        )
                    )
        else:
            expanded_entity_ids: set[str] = set()
            for relation in neighborhood.seed_relations:
                score = seed_scores[relation.relation_id]
                add_bucket(
                    GraphMatch("relation", "relation", relation.relation_id, "vector", None, score)
                )
                relations.append(self._relation(relation, origin="vector", vector_score=score))
                for entity in neighborhood.endpoint_entities.get(relation.relation_id, ()):
                    if entity.entity_id not in expanded_entity_ids:
                        if len(expanded_entity_ids) >= cap:
                            continue
                        expanded_entity_ids.add(entity.entity_id)
                    match = GraphMatch(
                        "relation",
                        "entity",
                        entity.entity_id,
                        "expanded",
                        relation.relation_id,
                        score,
                    )
                    add_bucket(match)
                    entities.append(
                        self._entity(
                            entity,
                            origin="expanded",
                            expanded_from=(relation.relation_id,),
                            vector_score=score,
                        )
                    )

        evidence: dict[tuple[str, str], tuple[str, ...]] = {}
        graph_kinds: tuple[Literal["entity", "relation"], ...] = ("entity", "relation")
        for kind in graph_kinds:
            logical_ids = [bucket.logical_id for bucket in buckets if bucket.kind == kind]
            source_ids = await self._repository.source_chunk_ids(
                kind=kind,
                logical_ids=logical_ids,
            )
            evidence.update(((kind, logical_id), ids) for logical_id, ids in source_ids.items())
        for bucket in buckets:
            bucket.chunk_ids = evidence.get((bucket.kind, bucket.logical_id), ())

        ordered_chunk_ids = tuple(
            dict.fromkeys(chunk_id for bucket in buckets for chunk_id in bucket.chunk_ids)
        )
        if not ordered_chunk_ids:
            raise RetrievalRouteUnavailableError(
                f"The {route} retrieval route has no active source chunks."
            )
        occurrences: dict[str, int] = {}
        for bucket in buckets:
            for chunk_id in set(bucket.chunk_ids):
                occurrences[chunk_id] = occurrences.get(chunk_id, 0) + 1

        selection_scores: dict[str, float] = {}
        selected_ids: tuple[str, ...]
        if self._settings.related_chunk_selection == "VECTOR":
            try:
                selected = await search_active_vectors(
                    store=self._stores["direct"],
                    repository=self._repository,
                    kind="chunk",
                    query_embedding=question_embedding,
                    workspace_id=self._repository.workspace_id,
                    top_k=candidate_top_k,
                    initial_candidates=(candidate_top_k * self._settings.oversample_factor),
                    candidate_cap=self._settings.candidate_cap,
                    record_ids=ordered_chunk_ids,
                )
                selected_ids = tuple(result.record_id for result in selected)
                selection_scores = {result.record_id: result.score for result in selected}
            except Exception as error:
                reasons.append(f"{route}:chunk_selection:{type(error).__name__}")
                selected_ids = self._weighted_chunk_ids(buckets, occurrences, limit=candidate_top_k)
        else:
            selected_ids = self._weighted_chunk_ids(buckets, occurrences, limit=candidate_top_k)

        candidates = tuple(
            self._graph_candidate(
                route=route,
                chunk_id=chunk_id,
                buckets=buckets,
                selection_score=selection_scores.get(chunk_id),
                rank=index,
            )
            for index, chunk_id in enumerate(selected_ids, start=1)
        )
        return _RouteSearchResult(
            candidates=candidates,
            vector_recall=tuple(
                RawVectorRecall(
                    route,
                    result.record_id,
                    index,
                    result.score,
                    tuple(evidence.get((route, result.record_id), ())),
                )
                for index, result in enumerate(vector_results, start=1)
            ),
            entities=self._merge_entities(entities),
            relations=self._merge_relations(relations),
            reasons=tuple(reasons),
        )

    @staticmethod
    def _weighted_chunk_ids(
        buckets: Sequence[_GraphBucket],
        occurrences: dict[str, int],
        *,
        limit: int,
    ) -> tuple[str, ...]:
        ordered = [
            sorted(set(bucket.chunk_ids), key=lambda chunk_id: (-occurrences[chunk_id], chunk_id))
            for bucket in buckets
        ]
        selected: list[str] = []
        seen: set[str] = set()
        positions = [0] * len(ordered)
        for index, chunk_ids in enumerate(ordered):
            quota = len(ordered) - index
            while positions[index] < len(chunk_ids) and quota > 0 and len(selected) < limit:
                chunk_id = chunk_ids[positions[index]]
                positions[index] += 1
                if chunk_id in seen:
                    continue
                seen.add(chunk_id)
                selected.append(chunk_id)
                quota -= 1
        while len(selected) < limit:
            added = False
            for index, chunk_ids in enumerate(ordered):
                while positions[index] < len(chunk_ids):
                    chunk_id = chunk_ids[positions[index]]
                    positions[index] += 1
                    if chunk_id in seen:
                        continue
                    seen.add(chunk_id)
                    selected.append(chunk_id)
                    added = True
                    break
                if len(selected) == limit:
                    break
            if not added:
                break
        return tuple(selected)

    @staticmethod
    def _graph_candidate(
        *,
        route: Literal["entity", "relation"],
        chunk_id: str,
        buckets: Sequence[_GraphBucket],
        selection_score: float | None,
        rank: int,
    ) -> RouteCandidate:
        matches: list[GraphMatch] = []
        for bucket in buckets:
            if chunk_id not in bucket.chunk_ids:
                continue
            for match in bucket.matches:
                if match not in matches:
                    matches.append(match)
        score = max(
            (match.vector_score for match in matches if match.vector_score is not None),
            default=0.0,
        )
        return RouteCandidate(
            chunk_id=chunk_id,
            route=route,
            score=score,
            logical_id=matches[0].logical_id if matches else None,
            graph_matches=tuple(matches),
            selection_score=selection_score,
            rank=rank,
            occurrence_count=sum(chunk_id in bucket.chunk_ids for bucket in buckets),
        )

    @staticmethod
    def _entity(
        record: ActiveGraphEntity,
        *,
        origin: Literal["vector", "expanded"],
        expanded_from: tuple[str, ...] = (),
        vector_score: float | None,
    ) -> RetrievedGraphEntity:
        return RetrievedGraphEntity(
            record.entity_id,
            record.normalized_name,
            record.display_name,
            record.entity_type,
            record.description,
            record.degree,
            origin,
            expanded_from,
            vector_score,
        )

    @staticmethod
    def _relation(
        record: ActiveGraphRelation,
        *,
        origin: Literal["vector", "expanded"],
        expanded_from: tuple[str, ...] = (),
        vector_score: float | None,
    ) -> RetrievedGraphRelation:
        return RetrievedGraphRelation(
            record.relation_id,
            record.canonical_source,
            record.canonical_target,
            record.keywords,
            record.description,
            record.weight,
            record.endpoint_degree,
            origin,
            expanded_from,
            vector_score,
        )

    @staticmethod
    def _merge_entities(
        values: Sequence[RetrievedGraphEntity],
    ) -> tuple[RetrievedGraphEntity, ...]:
        merged: dict[str, RetrievedGraphEntity] = {}
        for value in values:
            current = merged.get(value.entity_id)
            if current is None:
                merged[value.entity_id] = value
                continue
            expanded_from = tuple(dict.fromkeys((*current.expanded_from, *value.expanded_from)))
            scores = [
                score for score in (current.vector_score, value.vector_score) if score is not None
            ]
            merged[value.entity_id] = RetrievedGraphEntity(
                value.entity_id,
                value.normalized_name,
                value.display_name,
                value.entity_type,
                value.description,
                value.degree,
                "vector" if "vector" in {current.origin, value.origin} else "expanded",
                expanded_from,
                max(scores) if scores else None,
            )
        return tuple(merged.values())

    @staticmethod
    def _merge_relations(
        values: Sequence[RetrievedGraphRelation],
    ) -> tuple[RetrievedGraphRelation, ...]:
        merged: dict[str, RetrievedGraphRelation] = {}
        for value in values:
            current = merged.get(value.relation_id)
            if current is None:
                merged[value.relation_id] = value
                continue
            expanded_from = tuple(dict.fromkeys((*current.expanded_from, *value.expanded_from)))
            scores = [
                score for score in (current.vector_score, value.vector_score) if score is not None
            ]
            merged[value.relation_id] = RetrievedGraphRelation(
                value.relation_id,
                value.canonical_source,
                value.canonical_target,
                value.keywords,
                value.description,
                value.weight,
                value.endpoint_degree,
                "vector" if "vector" in {current.origin, value.origin} else "expanded",
                expanded_from,
                max(scores) if scores else None,
            )
        return tuple(merged.values())

    @staticmethod
    def _context(
        candidate: FusedCandidate,
        chunk: AuthoritativeChunk,
        *,
        rank: int,
    ) -> RetrievedContext:
        return RetrievedContext(
            chunk=chunk,
            retrieval_paths=tuple(candidate.retrieval_paths),
            matched_logical_ids=tuple(candidate.matched_logical_ids),
            route_scores=dict(candidate.route_scores),
            graph_matches=tuple(candidate.graph_matches),
            pre_rerank_rank=rank,
            duplicate_occurrences=max(1, candidate.occurrence_count),
            route_ranks=dict(candidate.route_ranks),
        )
