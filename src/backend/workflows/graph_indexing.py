"""Crash-safe async indexing across authoritative SQL and three vector routes."""

import asyncio
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
import logging
import math
from typing import Literal, Protocol

from backend.core.documents import Chunk, ChunkProjection, PreparedSourceSnapshot
from backend.core.graph import EntityEvidence, RelationEvidence, stable_hash
from backend.embeddings.contracts import (
    AsyncDenseEmbeddingClient,
    AsyncEmbeddingRuntime,
    SparseEmbedding,
)
from backend.persistence.graph_repository import (
    ActiveDocumentState,
    ActiveSourceState,
    AsyncGraphRepository,
    EntityAggregateWrite,
    GenerationSnapshot,
    GraphPointerBaseline,
    GraphPublicationConflictError,
    RelationAggregateWrite,
    SourceGenerationSnapshot,
    VectorPointerUpdate,
    VectorManifestEntry,
    VectorTombstone,
)
from backend.vector_store.contracts import (
    AsyncVectorStore,
    VectorKind,
    VectorRecord,
    physical_record_id,
)
from backend.workflows.graph_aggregation import (
    SummaryFunction,
    SummaryPolicy,
    aggregate_entity,
    aggregate_relation,
)
from backend.workflows.graph_extraction import ChunkGraphExtraction
from backend.workflows.llamaindex_nodes import (
    NodePublicationContext,
    chunk_to_text_node,
)


class GraphExtractor(Protocol):
    async def extract(self, *, chunk_id: str, text: str) -> ChunkGraphExtraction: ...


class _DocumentProjection(Protocol):
    @property
    def document_id(self) -> str: ...

    @property
    def relative_path(self) -> str: ...

    @property
    def content_hash(self) -> str: ...


class GraphIndexingError(RuntimeError):
    """Raised when a generation cannot be safely published."""


_logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class GraphIndexingResult:
    document_id: str
    generation_id: str | None
    status: Literal["indexed", "unchanged", "deleted"]
    chunk_count: int
    entity_count: int
    relation_count: int


def _collection_identity(stores: Sequence[AsyncVectorStore]) -> str:
    return "|".join(
        f"{store.identity.kind}:{store.identity.physical_name}:"
        f"{store.identity.schema_version}:"
        f"{store.identity.embedding_model}:{store.identity.embedding_dimension}:"
        f"{store.identity.metric}:{store.identity.vector_profile}:"
        f"{store.identity.embedding_revision or ''}:"
        f"{store.identity.sparse_protocol or ''}:"
        f"{int(store.identity.dense_normalized)}"
        for store in stores
    )


def _is_unchanged(
    state: ActiveDocumentState,
    *,
    document: _DocumentProjection,
    chunking_policy_version: str,
    collection_identity: str,
) -> bool:
    return (
        state.status == "indexed"
        and state.content_hash == document.content_hash
        and state.chunking_policy_version == chunking_policy_version
        and state.collection_identity == collection_identity
    )


def _revision(generation_id: str, logical_id: str) -> int:
    return int(stable_hash(f"{generation_id}\0{logical_id}")[:15], 16)


def _is_source_unchanged(
    state: ActiveSourceState,
    *,
    snapshot: PreparedSourceSnapshot,
    collection_identity: str,
    tombstone: bool,
) -> bool:
    source = snapshot.source
    return (
        state.status == ("deleted" if tombstone else "indexed")
        and state.content_hash == source.content_hash
        and state.source_version == source.source_version
        and state.parser_id == snapshot.parser_id
        and state.parser_version == snapshot.parser_version
        and state.chunking_policy_identity == snapshot.chunking_policy_identity
        and state.collection_identity == collection_identity
    )


def _validate_graph_stores(stores: Sequence[AsyncVectorStore]) -> None:
    if tuple(store.identity.kind for store in stores) != ("chunk", "entity", "relation"):
        raise GraphIndexingError("Graph indexing requires chunk, entity, and relation stores.")


@dataclass(frozen=True)
class _PreparedGraphData:
    entity_evidence: tuple[EntityEvidence, ...]
    relation_evidence: tuple[RelationEvidence, ...]
    entity_writes: tuple[EntityAggregateWrite, ...]
    relation_writes: tuple[RelationAggregateWrite, ...]
    entity_texts: tuple[str, ...]
    relation_texts: tuple[str, ...]
    affected_entity_ids: frozenset[str]
    affected_relation_ids: frozenset[str]
    pointer_baseline: tuple[GraphPointerBaseline, ...]


@dataclass(frozen=True)
class _ExtractedGraphData:
    entity_evidence: tuple[EntityEvidence, ...]
    relation_evidence: tuple[RelationEvidence, ...]


@dataclass(frozen=True)
class _GraphVectorBatch:
    chunk_records: tuple[VectorRecord, ...]
    entity_records: tuple[VectorRecord, ...]
    relation_records: tuple[VectorRecord, ...]


async def _validate_v2_vector_payloads(
    *,
    workspace_id: str,
    groups: Sequence[tuple[AsyncVectorStore, Sequence[VectorRecord]]],
) -> None:
    for store, records in groups:
        if store.identity.schema_version != "source-vector-v2" or not records:
            continue
        returned = await store.get_by_ids(
            record_ids=tuple(record.record_id for record in records),
            workspace_id=workspace_id,
        )
        by_physical_id = {item.physical_id: item for item in returned}
        for record in records:
            actual = by_physical_id.get(record.physical_id)
            if actual is None or actual.embedding is None:
                raise GraphIndexingError("Qdrant v2 vector readback is incomplete.")
            expected_embedding: Sequence[float] = record.embedding
            if store.identity.metric == "cosine":
                norm = math.sqrt(math.fsum(value * value for value in expected_embedding))
                if norm > 0:
                    expected_embedding = tuple(value / norm for value in expected_embedding)
            if len(actual.embedding) != len(expected_embedding) or any(
                not math.isclose(left, right, rel_tol=1e-6, abs_tol=1e-7)
                for left, right in zip(actual.embedding, expected_embedding, strict=True)
            ):
                raise GraphIndexingError("Qdrant v2 Dense vector readback does not match.")
            expected_sparse = record.sparse_embedding
            actual_sparse = actual.sparse_embedding
            if expected_sparse is None:
                if actual_sparse is not None:
                    raise GraphIndexingError(
                        "Qdrant v2 graph readback unexpectedly contains Sparse."
                    )
                continue
            if actual_sparse is None or actual_sparse.indices != expected_sparse.indices:
                raise GraphIndexingError("Qdrant v2 Sparse vector readback does not match.")
            if len(actual_sparse.values) != len(expected_sparse.values) or any(
                not math.isclose(left, right, rel_tol=1e-6, abs_tol=1e-7)
                for left, right in zip(actual_sparse.values, expected_sparse.values, strict=True)
            ):
                raise GraphIndexingError("Qdrant v2 Sparse vector readback does not match.")


async def _extract_chunks(
    chunks: Sequence[ChunkProjection],
    *,
    extractor: GraphExtractor,
    concurrency: int,
) -> tuple[ChunkGraphExtraction, ...]:
    if concurrency < 1:
        raise ValueError("Extraction concurrency must be positive.")
    semaphore = asyncio.Semaphore(concurrency)

    async def extract(chunk: ChunkProjection) -> ChunkGraphExtraction:
        async with semaphore:
            return await extractor.extract(chunk_id=chunk.chunk_id, text=chunk.text)

    # asyncio.gather preserves input order even when provider calls complete out of order.
    return tuple(await asyncio.gather(*(extract(chunk) for chunk in chunks)))


async def _prepare_graph_data(
    *,
    chunks: Sequence[ChunkProjection],
    generation_id: str,
    repository: AsyncGraphRepository,
    extractor: GraphExtractor,
    summarize: SummaryFunction,
    summary_policy: SummaryPolicy,
    extraction_concurrency: int,
    old_entity_ids: set[str],
    old_relation_ids: set[str],
    excluding_owner_id: str,
    extracted_graph: _ExtractedGraphData | None = None,
    capture_pointer_baseline: bool = False,
) -> _PreparedGraphData:
    if extracted_graph is None:
        extracted = await _extract_chunks(
            chunks, extractor=extractor, concurrency=extraction_concurrency
        )
        new_entities: list[EntityEvidence] = []
        new_relations: list[RelationEvidence] = []
        for chunk, extraction in zip(chunks, extracted, strict=True):
            entity_evidence, relation_evidence = extraction.evidence(chunk_id=chunk.chunk_id)
            new_entities.extend(entity_evidence)
            new_relations.extend(relation_evidence)
    else:
        new_entities = list(extracted_graph.entity_evidence)
        new_relations = list(extracted_graph.relation_evidence)

    entity_groups: dict[str, list[EntityEvidence]] = defaultdict(list)
    for entity_item in new_entities:
        entity_groups[entity_item.entity_id].append(entity_item)
    relation_groups: dict[str, list[RelationEvidence]] = defaultdict(list)
    for relation_item in new_relations:
        relation_groups[relation_item.relation_id].append(relation_item)

    affected_entity_ids = old_entity_ids | set(entity_groups)
    affected_relation_ids = old_relation_ids | set(relation_groups)
    pointer_baseline = (
        await repository.graph_pointer_baseline(
            entity_ids=tuple(affected_entity_ids),
            relation_ids=tuple(affected_relation_ids),
        )
        if capture_pointer_baseline
        else ()
    )
    for active_entity_item in await repository.active_entity_evidence(
        logical_ids=tuple(affected_entity_ids),
        excluding_document_id=excluding_owner_id,
    ):
        entity_groups[active_entity_item.entity_id].append(active_entity_item)
    for active_relation_item in await repository.active_relation_evidence(
        logical_ids=tuple(affected_relation_ids),
        excluding_document_id=excluding_owner_id,
    ):
        relation_groups[active_relation_item.relation_id].append(active_relation_item)

    entity_writes: list[EntityAggregateWrite] = []
    entity_texts: list[str] = []
    for logical_id in sorted(affected_entity_ids):
        entity_items = entity_groups.get(logical_id, [])
        if not entity_items:
            continue
        entity_aggregate = await aggregate_entity(
            entity_items, summarize=summarize, policy=summary_policy
        )
        revision = _revision(generation_id, logical_id)
        physical_id = physical_record_id(
            workspace_id=repository.workspace_id,
            record_id=logical_id,
            revision=revision,
        )
        entity_writes.append(
            EntityAggregateWrite(
                entity_aggregate.entity_id,
                entity_aggregate.normalized_name,
                entity_aggregate.display_name,
                entity_aggregate.entity_type,
                entity_aggregate.description,
                entity_aggregate.source_chunk_ids,
                revision,
                physical_id,
            )
        )
        entity_texts.append(f"{entity_aggregate.display_name}\n{entity_aggregate.description}")

    relation_writes: list[RelationAggregateWrite] = []
    relation_texts: list[str] = []
    for logical_id in sorted(affected_relation_ids):
        relation_items = relation_groups.get(logical_id, [])
        if not relation_items:
            continue
        relation_aggregate = await aggregate_relation(
            relation_items, summarize=summarize, policy=summary_policy
        )
        revision = _revision(generation_id, logical_id)
        physical_id = physical_record_id(
            workspace_id=repository.workspace_id,
            record_id=logical_id,
            revision=revision,
        )
        relation_writes.append(
            RelationAggregateWrite(
                relation_aggregate.relation_id,
                relation_aggregate.canonical_source,
                relation_aggregate.canonical_target,
                relation_aggregate.keywords,
                relation_aggregate.description,
                relation_aggregate.weight,
                relation_aggregate.source_chunk_ids,
                revision,
                physical_id,
            )
        )
        relation_texts.append(
            f"{','.join(relation_aggregate.keywords)}\t"
            f"{relation_aggregate.canonical_source}\n"
            f"{relation_aggregate.canonical_target}\n{relation_aggregate.description}"
        )

    return _PreparedGraphData(
        entity_evidence=tuple(new_entities),
        relation_evidence=tuple(new_relations),
        entity_writes=tuple(entity_writes),
        relation_writes=tuple(relation_writes),
        entity_texts=tuple(entity_texts),
        relation_texts=tuple(relation_texts),
        affected_entity_ids=frozenset(affected_entity_ids),
        affected_relation_ids=frozenset(affected_relation_ids),
        pointer_baseline=pointer_baseline,
    )


async def _write_graph_vectors(
    *,
    chunks: Sequence[ChunkProjection],
    graph: _PreparedGraphData,
    generation_id: str,
    ownership_metadata: Mapping[str, object],
    repository: AsyncGraphRepository,
    chunk_store: AsyncVectorStore,
    entity_store: AsyncVectorStore,
    relation_store: AsyncVectorStore,
    embedding: AsyncDenseEmbeddingClient,
    embedding_runtime: AsyncEmbeddingRuntime | None = None,
    node_context: NodePublicationContext | None = None,
    source_generation: SourceGenerationSnapshot | None = None,
) -> _GraphVectorBatch:
    chunk_texts = [chunk.text for chunk in chunks]
    texts = [*chunk_texts, *graph.entity_texts, *graph.relation_texts]
    chunk_sparse: tuple[SparseEmbedding | None, ...]
    vectors: tuple[Sequence[float], ...]
    if texts and embedding_runtime is not None:
        encoded = await embedding_runtime.encode(texts=texts, include_sparse=True)
        vectors = tuple(item.dense for item in encoded)
        chunk_sparse = tuple(item.sparse for item in encoded[: len(chunk_texts)])
        if any(item is None for item in chunk_sparse):
            raise GraphIndexingError("Local BGE-M3 did not return aligned Chunk sparse vectors.")
    else:
        vectors = tuple(await embedding.embed_texts(texts=texts)) if texts else ()
        chunk_sparse = (None,) * len(chunk_texts)
    if len(vectors) != len(texts):
        raise GraphIndexingError("Embedding response count does not match graph records.")

    chunk_vectors = vectors[: len(chunk_texts)]
    entity_offset = len(chunk_texts)
    relation_offset = entity_offset + len(graph.entity_writes)
    chunk_records: list[VectorRecord] = []
    for chunk, vector, sparse in zip(chunks, chunk_vectors, chunk_sparse, strict=True):
        metadata: dict[str, object]
        if isinstance(chunk, Chunk) and node_context is not None:
            node = chunk_to_text_node(chunk, node_context)
            metadata = dict(node.metadata)
        else:
            metadata = {
                "document_id": chunk.document_id,
                "source_path": chunk.source_path,
                "token_count": chunk.token_count,
                "heading_path": list(chunk.heading_path),
                "start_offset": chunk.start_offset,
                "end_offset": chunk.end_offset,
                "chunking_policy_version": chunk.chunking_policy_version,
            }
        metadata.update(ownership_metadata)
        metadata["source_ids"] = [chunk.chunk_id]
        chunk_records.append(
            VectorRecord(
                record_id=chunk.chunk_id,
                physical_id=physical_record_id(
                    workspace_id=repository.workspace_id,
                    record_id=chunk.chunk_id,
                    revision=generation_id,
                ),
                workspace_id=repository.workspace_id,
                content=chunk.text,
                embedding=vector,
                sparse_embedding=sparse,
                metadata=metadata,
            )
        )
    entity_records = tuple(
        VectorRecord(
            record_id=item.entity_id,
            physical_id=item.physical_id,
            workspace_id=repository.workspace_id,
            content=text,
            embedding=vectors[entity_offset + index],
            metadata={
                **ownership_metadata,
                "source_ids": list(item.source_chunk_ids),
            },
        )
        for index, (item, text) in enumerate(
            zip(graph.entity_writes, graph.entity_texts, strict=True)
        )
    )
    relation_records = tuple(
        VectorRecord(
            record_id=item.relation_id,
            physical_id=item.physical_id,
            workspace_id=repository.workspace_id,
            content=text,
            embedding=vectors[relation_offset + index],
            metadata={
                **ownership_metadata,
                "source_ids": list(item.source_chunk_ids),
            },
        )
        for index, (item, text) in enumerate(
            zip(graph.relation_writes, graph.relation_texts, strict=True)
        )
    )
    batch = _GraphVectorBatch(tuple(chunk_records), entity_records, relation_records)
    if source_generation is not None:
        record_groups: tuple[tuple[VectorKind, Sequence[VectorRecord]], ...] = (
            ("chunk", batch.chunk_records),
            ("entity", batch.entity_records),
            ("relation", batch.relation_records),
        )
        await repository.stage_source_vector_manifest(
            generation=source_generation,
            entries=tuple(
                VectorManifestEntry(kind, record.record_id, record.physical_id)
                for kind, records in record_groups
                for record in records
            ),
        )
    await asyncio.gather(
        chunk_store.upsert(batch.chunk_records),
        entity_store.upsert(batch.entity_records),
        relation_store.upsert(batch.relation_records),
    )
    await asyncio.gather(chunk_store.flush(), entity_store.flush(), relation_store.flush())
    await _validate_vector_writes(
        chunk_store=chunk_store,
        entity_store=entity_store,
        relation_store=relation_store,
        workspace_id=repository.workspace_id,
        chunk_records=batch.chunk_records,
        entity_records=batch.entity_records,
        relation_records=batch.relation_records,
    )
    await _validate_v2_vector_payloads(
        workspace_id=repository.workspace_id,
        groups=(
            (chunk_store, batch.chunk_records),
            (entity_store, batch.entity_records),
            (relation_store, batch.relation_records),
        ),
    )
    return batch


async def index_graph_document(
    *,
    document: _DocumentProjection,
    chunks: Sequence[ChunkProjection],
    chunking_policy_version: str,
    repository: AsyncGraphRepository,
    chunk_store: AsyncVectorStore,
    entity_store: AsyncVectorStore,
    relation_store: AsyncVectorStore,
    embedding: AsyncDenseEmbeddingClient,
    extractor: GraphExtractor,
    summarize: SummaryFunction,
    owner_id: str,
    embedding_runtime: AsyncEmbeddingRuntime | None = None,
    extraction_concurrency: int = 4,
    summary_policy: SummaryPolicy = SummaryPolicy(),
    tombstone: bool = False,
) -> GraphIndexingResult:
    stores = (chunk_store, entity_store, relation_store)
    _validate_graph_stores(stores)
    collection_identity = _collection_identity(stores)
    state = await repository.current_document_state(document.document_id)
    if not tombstone and _is_unchanged(
        state,
        document=document,
        chunking_policy_version=chunking_policy_version,
        collection_identity=collection_identity,
    ):
        return GraphIndexingResult(document.document_id, None, "unchanged", len(chunks), 0, 0)

    grant = await repository.acquire_document_lease(
        document_id=document.document_id, owner_id=owner_id
    )
    generation: GenerationSnapshot | None = None
    try:
        generation = await repository.begin_generation(
            grant=grant,
            source_path=document.relative_path,
            content_hash=document.content_hash,
            chunking_policy_version=chunking_policy_version,
            collection_identity=collection_identity,
            tombstone=tombstone,
        )
        indexed_chunks = () if tombstone else chunks
        await repository.store_chunks(generation=generation, chunks=indexed_chunks)
        old_chunk_ids = await repository.document_chunk_ids(document.document_id)
        old_entity_ids, old_relation_ids = await repository.document_graph_ids(document.document_id)
        graph = await _prepare_graph_data(
            chunks=indexed_chunks,
            generation_id=generation.generation_id,
            repository=repository,
            extractor=extractor,
            summarize=summarize,
            summary_policy=summary_policy,
            extraction_concurrency=extraction_concurrency,
            old_entity_ids=old_entity_ids,
            old_relation_ids=old_relation_ids,
            excluding_owner_id=document.document_id,
        )

        await repository.stage_graph_data(
            generation=generation,
            entity_evidence=graph.entity_evidence,
            relation_evidence=graph.relation_evidence,
            entities=graph.entity_writes,
            relations=graph.relation_writes,
        )
        vectors = await _write_graph_vectors(
            chunks=indexed_chunks,
            graph=graph,
            generation_id=generation.generation_id,
            ownership_metadata={"generation_id": generation.generation_id},
            repository=repository,
            chunk_store=chunk_store,
            entity_store=entity_store,
            relation_store=relation_store,
            embedding=embedding,
            embedding_runtime=embedding_runtime,
        )
        vector_written = await repository.transition_generation(
            generation=generation,
            expected_state="PREPARING",
            next_state="VECTOR_WRITTEN",
        )
        pointers = [
            VectorPointerUpdate(
                "chunk",
                record.record_id,
                record.physical_id,
                _revision(generation.generation_id, record.record_id),
            )
            for record in vectors.chunk_records
        ]
        pointers.extend(
            VectorPointerUpdate("entity", item.entity_id, item.physical_id, item.aggregate_revision)
            for item in graph.entity_writes
        )
        pointers.extend(
            VectorPointerUpdate(
                "relation", item.relation_id, item.physical_id, item.aggregate_revision
            )
            for item in graph.relation_writes
        )
        tombstones = [
            VectorTombstone("chunk", logical_id)
            for logical_id in sorted(
                old_chunk_ids - {record.record_id for record in vectors.chunk_records}
            )
        ]
        tombstones.extend(
            VectorTombstone("entity", logical_id)
            for logical_id in sorted(
                graph.affected_entity_ids - {item.entity_id for item in graph.entity_writes}
            )
        )
        tombstones.extend(
            VectorTombstone("relation", logical_id)
            for logical_id in sorted(
                graph.affected_relation_ids - {item.relation_id for item in graph.relation_writes}
            )
        )
        committed = await repository.publish_generation(
            grant=grant,
            generation=vector_written,
            pointers=pointers,
            tombstones=tombstones,
        )
        return GraphIndexingResult(
            document.document_id,
            committed.generation_id,
            "deleted" if tombstone else "indexed",
            len(vectors.chunk_records),
            len(vectors.entity_records),
            len(vectors.relation_records),
        )
    except Exception as error:
        if generation is not None:
            try:
                await repository.mark_generation_failed(
                    generation=generation, error_code=type(error).__name__
                )
            except Exception as failure_error:
                _logger.warning(
                    "generation failure recording failed: document_id=%s cause=%s",
                    document.document_id,
                    type(failure_error).__name__,
                )
        raise
    finally:
        await repository.release_document_lease(grant)


async def index_prepared_source(
    *,
    snapshot: PreparedSourceSnapshot,
    repository: AsyncGraphRepository,
    chunk_store: AsyncVectorStore,
    entity_store: AsyncVectorStore,
    relation_store: AsyncVectorStore,
    embedding: AsyncDenseEmbeddingClient,
    extractor: GraphExtractor,
    summarize: SummaryFunction,
    owner_id: str,
    embedding_runtime: AsyncEmbeddingRuntime | None = None,
    extraction_concurrency: int = 4,
    summary_policy: SummaryPolicy = SummaryPolicy(),
    tombstone: bool = False,
    source_lease_ttl: timedelta = timedelta(minutes=5),
    source_lease_renew_interval_seconds: float = 60.0,
    max_graph_publication_attempts: int = 3,
) -> tuple[GraphIndexingResult, ...]:
    """Publish the complete prepared snapshot as one fenced source generation."""
    if (
        source_lease_ttl <= timedelta(0)
        or source_lease_renew_interval_seconds <= 0
        or source_lease_renew_interval_seconds >= source_lease_ttl.total_seconds()
        or max_graph_publication_attempts < 1
    ):
        raise ValueError("Source publication retry and lease settings are invalid.")
    stores = (chunk_store, entity_store, relation_store)
    _validate_graph_stores(stores)
    collection_identity = _collection_identity(stores)
    state = await repository.current_source_state(snapshot.source.source_id)
    if _is_source_unchanged(
        state,
        snapshot=snapshot,
        collection_identity=collection_identity,
        tombstone=tombstone,
    ):
        return tuple(
            GraphIndexingResult(
                prepared.document.document_id,
                None,
                "unchanged",
                len(prepared.chunks),
                0,
                0,
            )
            for prepared in snapshot.prepared_documents
        )

    grant = await repository.acquire_source_lease(
        source_id=snapshot.source.source_id,
        owner_id=owner_id,
        ttl=source_lease_ttl,
    )
    generation: SourceGenerationSnapshot | None = None
    renewal_task: asyncio.Task[None] | None = None

    async def renew_source_lease() -> None:
        nonlocal grant
        while True:
            await asyncio.sleep(source_lease_renew_interval_seconds)
            grant = await repository.renew_source_lease(grant, ttl=source_lease_ttl)

    def raise_renewal_failure() -> None:
        if renewal_task is not None and renewal_task.done() and not renewal_task.cancelled():
            renewal_task.result()

    renewal_task = asyncio.create_task(renew_source_lease())
    try:
        chunks: tuple[Chunk, ...] = (
            ()
            if tombstone
            else tuple(
                chunk for prepared in snapshot.prepared_documents for chunk in prepared.chunks
            )
        )
        generation = await repository.begin_source_generation(
            grant=grant,
            relative_path=snapshot.source.relative_path,
            file_name=snapshot.source.file_name,
            media_type=snapshot.source.media_type,
            content_hash=snapshot.source.content_hash,
            source_version=snapshot.source.source_version,
            parser_id=snapshot.parser_id,
            parser_version=snapshot.parser_version,
            chunking_policy_identity=snapshot.chunking_policy_identity,
            collection_identity=collection_identity,
            tombstone=tombstone,
            expected_document_count=(0 if tombstone else len(snapshot.prepared_documents)),
            expected_chunk_count=len(chunks),
        )
        await repository.stage_source_documents(
            generation=generation,
            documents=() if tombstone else snapshot.prepared_documents,
        )
        await repository.stage_source_chunks(generation=generation, chunks=chunks)
        old_chunk_ids = await repository.source_owned_chunk_ids(snapshot.source.source_id)
        old_entity_ids, old_relation_ids = await repository.source_owned_graph_ids(
            snapshot.source.source_id
        )
        extracted_graph: _ExtractedGraphData | None = None
        for attempt in range(max_graph_publication_attempts):
            graph = await _prepare_graph_data(
                chunks=chunks,
                generation_id=generation.source_generation_id,
                repository=repository,
                extractor=extractor,
                summarize=summarize,
                summary_policy=summary_policy,
                extraction_concurrency=extraction_concurrency,
                old_entity_ids=old_entity_ids,
                old_relation_ids=old_relation_ids,
                excluding_owner_id=snapshot.source.source_id,
                extracted_graph=extracted_graph,
                capture_pointer_baseline=True,
            )
            extracted_graph = _ExtractedGraphData(
                graph.entity_evidence,
                graph.relation_evidence,
            )
            await repository.stage_source_graph_data(
                generation=generation,
                entity_evidence=graph.entity_evidence,
                relation_evidence=graph.relation_evidence,
                entities=graph.entity_writes,
                relations=graph.relation_writes,
            )
            vectors = await _write_graph_vectors(
                chunks=chunks,
                graph=graph,
                generation_id=generation.source_generation_id,
                ownership_metadata={
                    "source_id": snapshot.source.source_id,
                    "source_generation_id": generation.source_generation_id,
                },
                repository=repository,
                chunk_store=chunk_store,
                entity_store=entity_store,
                relation_store=relation_store,
                embedding=embedding,
                embedding_runtime=embedding_runtime,
                node_context=NodePublicationContext(
                    workspace_id=repository.workspace_id,
                    source_generation_id=generation.source_generation_id,
                ),
                source_generation=generation,
            )
            raise_renewal_failure()
            vector_written = await repository.transition_source_generation(
                generation=generation,
                expected_state="PREPARING",
                next_state="VECTOR_WRITTEN",
            )
            pointers = [
                VectorPointerUpdate(
                    "chunk",
                    record.record_id,
                    record.physical_id,
                    _revision(generation.source_generation_id, record.record_id),
                )
                for record in vectors.chunk_records
            ]
            pointers.extend(
                VectorPointerUpdate(
                    "entity", item.entity_id, item.physical_id, item.aggregate_revision
                )
                for item in graph.entity_writes
            )
            pointers.extend(
                VectorPointerUpdate(
                    "relation", item.relation_id, item.physical_id, item.aggregate_revision
                )
                for item in graph.relation_writes
            )
            tombstones = [
                VectorTombstone("chunk", logical_id)
                for logical_id in sorted(
                    old_chunk_ids - {record.record_id for record in vectors.chunk_records}
                )
            ]
            tombstones.extend(
                VectorTombstone("entity", logical_id)
                for logical_id in sorted(
                    graph.affected_entity_ids - {item.entity_id for item in graph.entity_writes}
                )
            )
            tombstones.extend(
                VectorTombstone("relation", logical_id)
                for logical_id in sorted(
                    graph.affected_relation_ids
                    - {item.relation_id for item in graph.relation_writes}
                )
            )
            raise_renewal_failure()
            try:
                committed = await repository.publish_source_generation(
                    grant=grant,
                    generation=vector_written,
                    pointers=pointers,
                    tombstones=tombstones,
                    graph_baseline=graph.pointer_baseline,
                )
            except GraphPublicationConflictError:
                if attempt + 1 >= max_graph_publication_attempts:
                    raise
                generation = await repository.reopen_source_generation_for_graph_retry(
                    grant=grant,
                    generation=vector_written,
                )
                continue
            return tuple(
                GraphIndexingResult(
                    prepared.document.document_id,
                    committed.source_generation_id,
                    "deleted" if tombstone else "indexed",
                    0 if tombstone else len(prepared.chunks),
                    len(vectors.entity_records),
                    len(vectors.relation_records),
                )
                for prepared in snapshot.prepared_documents
            )
        raise GraphIndexingError("Source graph publication retry budget was exhausted.")
    except asyncio.CancelledError as error:
        if generation is not None:
            await _record_source_generation_failure(
                repository=repository,
                generation=generation,
                error=error,
            )
        raise
    except Exception as error:
        if generation is not None:
            await _record_source_generation_failure(
                repository=repository,
                generation=generation,
                error=error,
            )
        raise
    finally:
        if renewal_task is not None:
            renewal_task.cancel()
            await asyncio.gather(renewal_task, return_exceptions=True)
        try:
            released = await repository.release_source_lease(grant)
            if not released:
                _logger.warning(
                    "source lease was already stale at release: source_id=%s",
                    snapshot.source.source_id,
                )
        except Exception as release_error:
            # Lease cleanup is bounded by TTL and must not mask publication outcome.
            _logger.warning(
                "source lease release failed: source_id=%s cause=%s",
                snapshot.source.source_id,
                type(release_error).__name__,
            )


async def _record_source_generation_failure(
    *,
    repository: AsyncGraphRepository,
    generation: SourceGenerationSnapshot,
    error: BaseException,
) -> None:
    try:
        await asyncio.shield(
            repository.mark_source_generation_failed(
                generation=generation,
                error_code=type(error).__name__,
            )
        )
    except Exception as failure_error:
        _logger.warning(
            "source generation failure recording failed: source_id=%s cause=%s",
            generation.source_id,
            type(failure_error).__name__,
        )


async def _validate_vector_writes(
    *,
    chunk_store: AsyncVectorStore,
    entity_store: AsyncVectorStore,
    relation_store: AsyncVectorStore,
    workspace_id: str,
    chunk_records: Sequence[VectorRecord],
    entity_records: Sequence[VectorRecord],
    relation_records: Sequence[VectorRecord],
) -> None:
    async def validate(store: AsyncVectorStore, records: Sequence[VectorRecord]) -> None:
        if not records:
            return
        found = await store.get_by_ids(
            record_ids=[record.record_id for record in records], workspace_id=workspace_id
        )
        found_ids = {record.physical_id for record in found}
        expected_ids = {record.physical_id for record in records}
        if not expected_ids.issubset(found_ids):
            raise GraphIndexingError("Vector write read-back validation failed.")

    await asyncio.gather(
        validate(chunk_store, chunk_records),
        validate(entity_store, entity_records),
        validate(relation_store, relation_records),
    )
