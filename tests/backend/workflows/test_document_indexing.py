"""Offline workflow contract tests for ordered, retryable persistent indexing."""

from dataclasses import dataclass
from typing import Literal

import pytest
from llama_index.core.embeddings.mock_embed_model import MockEmbedding
from llama_index.vector_stores.chroma import ChromaVectorStore

from backend.core.contracts import MarkdownChunk
from backend.loaders.markdown_source import MarkdownDocument
from backend.persistence.repository import DocumentBusyError, IndexState
from backend.vector_store.chroma_store import CollectionIdentity
from backend.workflows.document_indexing import index_document
from backend.workflows.llamaindex_index import create_storage_context, create_vector_index


@dataclass
class FakeRepository:
    prior_state: IndexState
    failed: str | None = None
    unchanged: bool = False
    indexed_count: int | None = None

    def begin_attempt(self, **_: object) -> tuple[str, IndexState]:
        return "attempt-1", self.prior_state

    def mark_unchanged(self, **_: object) -> None:
        self.unchanged = True

    def mark_indexed(self, *, chunk_count: int, **_: object) -> None:
        self.indexed_count = chunk_count

    def mark_failed(self, *, error_code: str, **_: object) -> None:
        self.failed = error_code


class FakeStore:
    def __init__(self) -> None:
        self.deleted: list[str] = []

    def delete_document(self, *, document_id: str) -> None:
        self.deleted.append(document_id)

    def as_llamaindex_store(self) -> ChromaVectorStore:
        raise AssertionError("The indexing workflow must not reconstruct a Chroma adapter.")


class FailingStore(FakeStore):
    def delete_document(self, *, document_id: str) -> None:
        raise RuntimeError("offline fake write failure")


def _document() -> MarkdownDocument:
    return MarkdownDocument("doc", "guide.md", "guide.md", "hash", "# guide")


def _chunk() -> MarkdownChunk:
    return MarkdownChunk(
        "doc",
        "doc:hash:0",
        0,
        "# guide",
        "guide.md",
        "hash",
        "markdown-clean-bge-v2:test",
        2,
        ("guide",),
        0,
        7,
    )


def _state(
    *,
    content_hash: str | None = None,
    chunking_policy_version: str | None = None,
    collection_name: str | None = None,
    embedding_model: str | None = None,
    embedding_dimension: int | None = None,
    status: Literal["indexing", "indexed", "failed"] | None = None,
) -> IndexState:
    return IndexState(
        document_id="doc", content_hash=content_hash, chunking_policy_version=chunking_policy_version,
        collection_name=collection_name, embedding_model=embedding_model,
        embedding_dimension=embedding_dimension, status=status,
    )


def _index():
    from llama_index.core.vector_stores.simple import SimpleVectorStore

    return create_vector_index(
        storage_context=create_storage_context(vector_store=SimpleVectorStore()),
        embed_model=MockEmbedding(embed_dim=1024),
    )


def test_changed_document_deletes_then_indexes_before_metadata_success() -> None:
    repository, store = FakeRepository(_state()), FakeStore()
    result = index_document(
        document=_document(), chunks=[_chunk()], identity=CollectionIdentity(),
        repository=repository, vector_store=store, index=_index(),
    )
    assert result.status == "indexed"
    assert store.deleted == ["doc"]
    assert repository.indexed_count == 1


def test_compatible_indexed_document_is_a_noop_without_vector_access() -> None:
    identity = CollectionIdentity()
    repository, store = FakeRepository(_state(
        content_hash="hash", chunking_policy_version=identity.chunking_policy_version,
        collection_name=identity.name, embedding_model=identity.embedding_model,
        embedding_dimension=identity.embedding_dimension, status="indexed",
    )), FakeStore()
    result = index_document(
        document=_document(), chunks=[_chunk()], identity=identity,
        repository=repository, vector_store=store, index=_index(),
    )
    assert result.status == "unchanged"
    assert repository.unchanged and not store.deleted


def test_policy_change_reindexes_even_when_content_is_unchanged() -> None:
    identity = CollectionIdentity(chunking_policy_version="markdown-clean-bge-v2:new")
    repository, store = FakeRepository(
        _state(
            content_hash="hash",
            chunking_policy_version="markdown-clean-bge-v2:old",
            collection_name=identity.name,
            embedding_model=identity.embedding_model,
            embedding_dimension=identity.embedding_dimension,
            status="indexed",
        )
    ), FakeStore()

    result = index_document(
        document=_document(),
        chunks=[_chunk()],
        identity=identity,
        repository=repository,
        vector_store=store,
        index=_index(),
    )

    assert result.status == "indexed"
    assert store.deleted == ["doc"]


def test_collection_name_changes_with_chunking_policy() -> None:
    old_identity = CollectionIdentity(chunking_policy_version="markdown-clean-bge-v2:old")
    new_identity = CollectionIdentity(chunking_policy_version="markdown-clean-bge-v2:new")

    assert old_identity.name != new_identity.name
    assert ":" not in old_identity.name
    assert old_identity.name == CollectionIdentity(
        chunking_policy_version="markdown-clean-bge-v2:old"
    ).name
    assert old_identity.name != CollectionIdentity(
        embedding_dimension=2048,
        chunking_policy_version=old_identity.chunking_policy_version,
    ).name


def test_vector_failure_is_recorded_for_retry() -> None:
    repository = FakeRepository(_state())
    with pytest.raises(RuntimeError):
        index_document(
            document=_document(), chunks=[_chunk()], identity=CollectionIdentity(),
            repository=repository, vector_store=FailingStore(), index=_index(),
        )
    assert repository.failed == "RuntimeError"


def test_busy_document_is_exposed_without_vector_access() -> None:
    class BusyRepository(FakeRepository):
        def begin_attempt(self, **_: object) -> tuple[str, IndexState]:
            raise DocumentBusyError("busy")

    with pytest.raises(DocumentBusyError):
        index_document(
            document=_document(), chunks=[_chunk()], identity=CollectionIdentity(),
            repository=BusyRepository(_state()), vector_store=FakeStore(), index=_index(),
        )
