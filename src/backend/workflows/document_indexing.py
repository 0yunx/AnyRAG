"""Synchronous, retryable coordination across Markdown, vectors, and SQLite."""

from dataclasses import dataclass
from typing import Literal, Protocol, Sequence

from llama_index.core import VectorStoreIndex

from backend.core.contracts import CollectionIdentity
from backend.core.documents import ChunkProjection
from backend.persistence.repository import IngestionRepository, IndexState
from backend.vector_store.contracts import DocumentVectorStore
from backend.workflows.llamaindex_nodes import markdown_chunk_to_text_node


@dataclass(frozen=True)
class IndexDocumentResult:
    """Safe synchronous outcome returned to the future API boundary."""

    status: Literal["indexed", "unchanged"]
    chunk_count: int


class _DocumentProjection(Protocol):
    @property
    def document_id(self) -> str: ...

    @property
    def relative_path(self) -> str: ...

    @property
    def content_hash(self) -> str: ...


def _is_unchanged(state: IndexState, identity: CollectionIdentity, content_hash: str) -> bool:
    return (
        state.status == "indexed"
        and state.content_hash == content_hash
        and state.chunking_policy_version == identity.chunking_policy_version
        and state.collection_name == identity.name
        and state.embedding_model == identity.embedding_model
        and state.embedding_dimension == identity.embedding_dimension
    )


def index_document(
    *,
    document: _DocumentProjection,
    chunks: Sequence[ChunkProjection],
    identity: CollectionIdentity,
    repository: IngestionRepository,
    vector_store: DocumentVectorStore,
    index: VectorStoreIndex,
) -> IndexDocumentResult:
    """Index one document, recording partial failures so the next retry starts cleanly."""
    attempt_id, prior_state = repository.begin_attempt(
        document_id=document.document_id,
        source_path=document.relative_path,
        content_hash=document.content_hash,
        identity=identity,
    )
    if _is_unchanged(prior_state, identity, document.content_hash):
        repository.mark_unchanged(attempt_id=attempt_id)
        return IndexDocumentResult(status="unchanged", chunk_count=0)
    try:
        vector_store.delete_document(document_id=document.document_id)
        nodes = [markdown_chunk_to_text_node(chunk) for chunk in chunks]
        if nodes:
            index.insert_nodes(nodes)
        repository.mark_indexed(attempt_id=attempt_id, chunk_count=len(nodes))
        return IndexDocumentResult(status="indexed", chunk_count=len(nodes))
    except Exception as error:
        try:
            repository.mark_failed(attempt_id=attempt_id, error_code=type(error).__name__)
        except Exception as metadata_error:
            raise metadata_error from error
        raise
