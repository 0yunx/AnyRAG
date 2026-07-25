"""Crash-safe async indexing across authoritative SQL and three vector routes."""

import asyncio
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
import logging
from typing import Literal, Protocol

from backend.core.contracts import MarkdownChunk
from backend.core.documents import PreparedSourceSnapshot
from backend.core.graph import EntityEvidence, RelationEvidence, stable_hash
from backend.embeddings.openai_compatible import AsyncEmbeddingClient
from backend.loaders.markdown_source import MarkdownDocument
from backend.persistence.graph_repository import (
    ActiveDocumentState,
    AsyncGraphRepository,
    EntityAggregateWrite,
    GenerationSnapshot,
    RelationAggregateWrite,
    VectorPointerUpdate,
    VectorTombstone,
)
from backend.vector_store.async_chroma import physical_record_id
from backend.vector_store.contracts import AsyncVectorStore, VectorRecord
from backend.workflows.graph_aggregation import (
    SummaryFunction,
    SummaryPolicy,
    aggregate_entity,
    aggregate_relation,
)
from backend.workflows.graph_extraction import ChunkGraphExtraction
from backend.workflows.legacy_projection import to_markdown_chunk, to_markdown_document


class GraphExtractor(Protocol):
    async def extract(self, *, chunk_id: str, text: str) -> ChunkGraphExtraction: ...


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
        f"{store.identity.kind}:{store.identity.name}:{store.identity.schema_version}:"
        f"{store.identity.embedding_model}:{store.identity.embedding_dimension}:"
        f"{store.identity.metric}"
        for store in stores
    )


def _is_unchanged(
    state: ActiveDocumentState,
    *,
    document: MarkdownDocument,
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


async def _extract_chunks(
    chunks: Sequence[MarkdownChunk],
    *,
    extractor: GraphExtractor,
    concurrency: int,
) -> tuple[ChunkGraphExtraction, ...]:
    if concurrency < 1:
        raise ValueError("Extraction concurrency must be positive.")
    semaphore = asyncio.Semaphore(concurrency)

    async def extract(chunk: MarkdownChunk) -> ChunkGraphExtraction:
        async with semaphore:
            return await extractor.extract(chunk_id=chunk.chunk_id, text=chunk.text)

    # asyncio.gather preserves input order even when provider calls complete out of order.
    return tuple(await asyncio.gather(*(extract(chunk) for chunk in chunks)))


async def index_graph_document(
    *,
    document: MarkdownDocument,
    chunks: Sequence[MarkdownChunk],
    chunking_policy_version: str,
    repository: AsyncGraphRepository,
    chunk_store: AsyncVectorStore,
    entity_store: AsyncVectorStore,
    relation_store: AsyncVectorStore,
    embedding: AsyncEmbeddingClient,
    extractor: GraphExtractor,
    summarize: SummaryFunction,
    owner_id: str,
    extraction_concurrency: int = 4,
    summary_policy: SummaryPolicy = SummaryPolicy(),
    tombstone: bool = False,
) -> GraphIndexingResult:
    stores = (chunk_store, entity_store, relation_store)
    if tuple(store.identity.kind for store in stores) != ("chunk", "entity", "relation"):
        raise GraphIndexingError("Graph indexing requires chunk, entity, and relation stores.")
    collection_identity = _collection_identity(stores)
    state = await repository.current_document_state(document.document_id)
    if not tombstone and _is_unchanged(
        state,
        document=document,
        chunking_policy_version=chunking_policy_version,
        collection_identity=collection_identity,
    ):
        return GraphIndexingResult(
            document.document_id, None, "unchanged", len(chunks), 0, 0
        )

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
        extracted = () if tombstone else await _extract_chunks(
            indexed_chunks, extractor=extractor, concurrency=extraction_concurrency
        )
        new_entities: list[EntityEvidence] = []
        new_relations: list[RelationEvidence] = []
        for chunk, extraction in zip(indexed_chunks, extracted, strict=True):
            entity_evidence, relation_evidence = extraction.evidence(chunk_id=chunk.chunk_id)
            new_entities.extend(entity_evidence)
            new_relations.extend(relation_evidence)

        entity_groups: dict[str, list[EntityEvidence]] = defaultdict(list)
        for entity_item in new_entities:
            entity_groups[entity_item.entity_id].append(entity_item)
        relation_groups: dict[str, list[RelationEvidence]] = defaultdict(list)
        for relation_item in new_relations:
            relation_groups[relation_item.relation_id].append(relation_item)
        affected_entity_ids = old_entity_ids | set(entity_groups)
        affected_relation_ids = old_relation_ids | set(relation_groups)
        for active_entity_item in await repository.active_entity_evidence(
            logical_ids=tuple(affected_entity_ids),
            excluding_document_id=document.document_id,
        ):
            entity_groups[active_entity_item.entity_id].append(active_entity_item)
        for active_relation_item in await repository.active_relation_evidence(
            logical_ids=tuple(affected_relation_ids),
            excluding_document_id=document.document_id,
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
            revision = _revision(generation.generation_id, logical_id)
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
            entity_texts.append(
                f"{entity_aggregate.display_name}\n{entity_aggregate.description}"
            )

        relation_writes: list[RelationAggregateWrite] = []
        relation_texts: list[str] = []
        for logical_id in sorted(affected_relation_ids):
            relation_items = relation_groups.get(logical_id, [])
            if not relation_items:
                continue
            relation_aggregate = await aggregate_relation(
                relation_items, summarize=summarize, policy=summary_policy
            )
            revision = _revision(generation.generation_id, logical_id)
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

        await repository.stage_graph_data(
            generation=generation,
            entity_evidence=new_entities,
            relation_evidence=new_relations,
            entities=entity_writes,
            relations=relation_writes,
        )
        chunk_texts = [chunk.text for chunk in indexed_chunks]
        texts = [*chunk_texts, *entity_texts, *relation_texts]
        vectors = tuple(await embedding.embed_texts(texts=texts)) if texts else ()
        if len(vectors) != len(texts):
            raise GraphIndexingError("Embedding response count does not match graph records.")
        chunk_vectors = vectors[: len(chunk_texts)]
        entity_offset = len(chunk_texts)
        relation_offset = entity_offset + len(entity_writes)

        chunk_records = [
            VectorRecord(
                record_id=chunk.chunk_id,
                physical_id=physical_record_id(
                    workspace_id=repository.workspace_id,
                    record_id=chunk.chunk_id,
                    revision=generation.generation_id,
                ),
                workspace_id=repository.workspace_id,
                content=chunk.text,
                embedding=vector,
                metadata={
                    "document_id": chunk.document_id,
                    "generation_id": generation.generation_id,
                    "source_path": chunk.source_path,
                    "token_count": chunk.token_count,
                    "heading_path": list(chunk.heading_path),
                    "start_offset": chunk.start_offset,
                    "end_offset": chunk.end_offset,
                    "chunking_policy_version": chunk.chunking_policy_version,
                    "source_ids": [chunk.chunk_id],
                },
            )
            for chunk, vector in zip(indexed_chunks, chunk_vectors, strict=True)
        ]
        entity_records = [
            VectorRecord(
                record_id=item.entity_id,
                physical_id=item.physical_id,
                workspace_id=repository.workspace_id,
                content=text,
                embedding=vectors[entity_offset + index],
                metadata={"source_ids": list(item.source_chunk_ids)},
            )
            for index, (item, text) in enumerate(zip(entity_writes, entity_texts, strict=True))
        ]
        relation_records = [
            VectorRecord(
                record_id=item.relation_id,
                physical_id=item.physical_id,
                workspace_id=repository.workspace_id,
                content=text,
                embedding=vectors[relation_offset + index],
                metadata={"source_ids": list(item.source_chunk_ids)},
            )
            for index, (item, text) in enumerate(zip(relation_writes, relation_texts, strict=True))
        ]
        await asyncio.gather(
            chunk_store.upsert(chunk_records),
            entity_store.upsert(entity_records),
            relation_store.upsert(relation_records),
        )
        await asyncio.gather(*(store.flush() for store in stores))
        await _validate_vector_writes(
            chunk_store=chunk_store,
            entity_store=entity_store,
            relation_store=relation_store,
            workspace_id=repository.workspace_id,
            chunk_records=chunk_records,
            entity_records=entity_records,
            relation_records=relation_records,
        )
        vector_written = await repository.transition_generation(
            generation=generation,
            expected_state="PREPARING",
            next_state="VECTOR_WRITTEN",
        )
        pointers = [
            VectorPointerUpdate(
                "chunk", record.record_id, record.physical_id, _revision(generation.generation_id, record.record_id)
            )
            for record in chunk_records
        ]
        pointers.extend(
            VectorPointerUpdate(
                "entity", item.entity_id, item.physical_id, item.aggregate_revision
            )
            for item in entity_writes
        )
        pointers.extend(
            VectorPointerUpdate(
                "relation", item.relation_id, item.physical_id, item.aggregate_revision
            )
            for item in relation_writes
        )
        tombstones = [
            VectorTombstone("chunk", logical_id)
            for logical_id in sorted(old_chunk_ids - {record.record_id for record in chunk_records})
        ]
        tombstones.extend(
            VectorTombstone("entity", logical_id)
            for logical_id in sorted(affected_entity_ids - set(entity_groups))
        )
        tombstones.extend(
            VectorTombstone("relation", logical_id)
            for logical_id in sorted(affected_relation_ids - set(relation_groups))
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
            len(chunk_records),
            len(entity_records),
            len(relation_records),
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
    embedding: AsyncEmbeddingClient,
    extractor: GraphExtractor,
    summarize: SummaryFunction,
    owner_id: str,
    extraction_concurrency: int = 4,
    summary_policy: SummaryPolicy = SummaryPolicy(),
) -> tuple[GraphIndexingResult, ...]:
    """Publish every prepared document in ``snapshot`` through the graph publisher.

    The snapshot is the sole parse/chunk input: each ``PreparedDocument`` is
    projected to its legacy ``(MarkdownDocument, MarkdownChunk)`` shape and
    delegated to the legacy ``index_graph_document`` helper. No source reload,
    re-parse or re-chunk happens here (design.md ``Workflow and Publication``:
    direct and graph publishers receive the same aggregate and may derive
    storage-specific records but cannot alter text, identity or provenance).
    The legacy ``index_graph_document`` helper remains the single
    generation/lease/commit boundary.
    """
    results: list[GraphIndexingResult] = []
    chunking_policy_version = snapshot.chunking_policy_identity
    for prepared in snapshot.prepared_documents:
        document = to_markdown_document(prepared, source=snapshot.source)
        chunks = [to_markdown_chunk(chunk) for chunk in prepared.chunks]
        result = await index_graph_document(
            document=document,
            chunks=chunks,
            chunking_policy_version=chunking_policy_version,
            repository=repository,
            chunk_store=chunk_store,
            entity_store=entity_store,
            relation_store=relation_store,
            embedding=embedding,
            extractor=extractor,
            summarize=summarize,
            owner_id=owner_id,
            extraction_concurrency=extraction_concurrency,
            summary_policy=summary_policy,
        )
        results.append(result)
    return tuple(results)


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

