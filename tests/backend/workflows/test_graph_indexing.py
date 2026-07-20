"""Graph generation orchestration tests run without SQL, Chroma, or provider calls."""

import asyncio
from dataclasses import replace
from typing import Sequence

from backend.core.contracts import CHUNKING_POLICY_VERSION, MarkdownChunk
from backend.loaders.markdown_source import MarkdownDocument
from backend.persistence.graph_repository import (
    ActiveDocumentState,
    GenerationSnapshot,
    LeaseGrant,
)
from backend.vector_store.contracts import (
    VectorCollectionIdentity,
    VectorRecord,
    VectorSearchResult,
)
from backend.workflows.graph_extraction import ChunkGraphExtraction
from backend.workflows.graph_indexing import index_graph_document


class FakeRepository:
    workspace_id = "default"

    def __init__(self) -> None:
        self.events: list[str] = []
        self.failed: str | None = None
        self.pointers: Sequence[object] = ()
        self.begin_kwargs: dict[str, object] = {}

    async def current_document_state(self, _: str) -> ActiveDocumentState:
        return ActiveDocumentState(None, None, None, None)

    async def acquire_document_lease(self, **_: object) -> LeaseGrant:
        self.events.append("lease")
        from datetime import datetime, timezone

        return LeaseGrant("doc", "worker", 1, datetime.now(timezone.utc))

    async def begin_generation(self, **kwargs: object) -> GenerationSnapshot:
        self.events.append("begin")
        self.begin_kwargs = kwargs
        return GenerationSnapshot("generation", "doc", "PREPARING", 1, False)

    async def store_chunks(self, **_: object) -> None:
        self.events.append("chunks")

    async def document_graph_ids(self, _: str) -> tuple[set[str], set[str]]:
        return set(), set()

    async def document_chunk_ids(self, _: str) -> set[str]:
        return set()

    async def active_entity_evidence(self, **_: object) -> tuple[()]:
        return ()

    async def active_relation_evidence(self, **_: object) -> tuple[()]:
        return ()

    async def stage_graph_data(self, **_: object) -> None:
        self.events.append("graph")

    async def transition_generation(
        self, *, generation: GenerationSnapshot, **_: object
    ) -> GenerationSnapshot:
        self.events.append("vector_written")
        return replace(generation, state="VECTOR_WRITTEN")

    async def publish_generation(
        self, *, generation: GenerationSnapshot, pointers: Sequence[object], **_: object
    ) -> GenerationSnapshot:
        self.events.append("published")
        self.pointers = pointers
        return replace(generation, state="COMMITTED")

    async def mark_generation_failed(self, *, error_code: str, **_: object) -> None:
        self.failed = error_code

    async def release_document_lease(self, _: LeaseGrant) -> bool:
        self.events.append("released")
        return True


class FakeStore:
    def __init__(self, kind: str) -> None:
        self.identity = VectorCollectionIdentity(f"{kind}-v1", kind)  # type: ignore[arg-type]
        self.records: list[VectorRecord] = []
        self.events: list[str] = []

    async def upsert(self, records: Sequence[VectorRecord]) -> None:
        self.records.extend(records)
        self.events.append("upsert")

    async def get_by_ids(self, **_: object) -> Sequence[VectorSearchResult]:
        return tuple(
            VectorSearchResult(record.record_id, record.physical_id, 1.0, {})
            for record in self.records
        )

    async def flush(self) -> None:
        self.events.append("flush")


class FakeEmbedding:
    def __init__(self) -> None:
        self.calls: list[tuple[str, ...]] = []

    async def embed_texts(self, *, texts: Sequence[str]) -> Sequence[Sequence[float]]:
        self.calls.append(tuple(texts))
        return tuple([0.0] * 1024 for _ in texts)


class FakeExtractor:
    async def extract(self, **_: object) -> ChunkGraphExtraction:
        return ChunkGraphExtraction.model_validate(
            {
                "entities": [
                    {"name": "Azure", "entity_type": "platform", "description": "Cloud", "evidence": "Azure"},
                    {"name": "OAuth", "entity_type": "protocol", "description": "Auth", "evidence": "OAuth"},
                ],
                "relations": [
                    {
                        "source": "Azure",
                        "target": "OAuth",
                        "description": "Supports",
                        "keywords": ["authentication"],
                        "evidence": "Azure supports OAuth",
                    }
                ],
            }
        )


def test_generation_publishes_only_after_one_embedding_batch_and_vector_readback() -> None:
    async def summarize(_: str, __: str, values: Sequence[str]) -> str:
        return "\n".join(values)

    async def scenario() -> None:
        repository = FakeRepository()
        embedding = FakeEmbedding()
        chunk_store, entity_store, relation_store = (
            FakeStore("chunk"),
            FakeStore("entity"),
            FakeStore("relation"),
        )
        document = MarkdownDocument("doc", "guide.md", "guide.md", "hash", "# Guide")
        chunk = MarkdownChunk(
            "doc",
            "doc:hash:0",
            0,
            "# Guide",
            "guide.md",
            "hash",
            CHUNKING_POLICY_VERSION,
            2,
            ("Guide",),
            0,
            len("# Guide"),
        )
        result = await index_graph_document(
            document=document,
            chunks=[chunk],
            chunking_policy_version=CHUNKING_POLICY_VERSION,
            repository=repository,  # type: ignore[arg-type]
            chunk_store=chunk_store,  # type: ignore[arg-type]
            entity_store=entity_store,  # type: ignore[arg-type]
            relation_store=relation_store,  # type: ignore[arg-type]
            embedding=embedding,
            extractor=FakeExtractor(),
            summarize=summarize,
            owner_id="worker",
        )
        assert result.status == "indexed"
        assert len(embedding.calls) == 1 and len(embedding.calls[0]) == 4
        assert [len(store.records) for store in (chunk_store, entity_store, relation_store)] == [1, 2, 1]
        assert repository.events == [
            "lease",
            "begin",
            "chunks",
            "graph",
            "vector_written",
            "published",
            "released",
        ]
        assert len(repository.pointers) == 4

    asyncio.run(scenario())


def test_empty_document_generation_receives_explicit_current_policy() -> None:
    async def summarize(_: str, __: str, values: Sequence[str]) -> str:
        return "\n".join(values)

    async def scenario() -> None:
        repository = FakeRepository()
        stores = (FakeStore("chunk"), FakeStore("entity"), FakeStore("relation"))
        result = await index_graph_document(
            document=MarkdownDocument("doc", "empty.md", "empty.md", "hash", ""),
            chunks=(),
            chunking_policy_version="markdown-clean-bge-v2:empty-policy",
            repository=repository,  # type: ignore[arg-type]
            chunk_store=stores[0],  # type: ignore[arg-type]
            entity_store=stores[1],  # type: ignore[arg-type]
            relation_store=stores[2],  # type: ignore[arg-type]
            embedding=FakeEmbedding(),
            extractor=FakeExtractor(),
            summarize=summarize,
            owner_id="worker",
        )
        assert result.status == "indexed"
        assert repository.begin_kwargs["chunking_policy_version"] == (
            "markdown-clean-bge-v2:empty-policy"
        )

    asyncio.run(scenario())
