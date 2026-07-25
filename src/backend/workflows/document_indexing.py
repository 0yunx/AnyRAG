"""Synchronous, retryable coordination across Markdown, Chroma, and SQLite."""

from dataclasses import dataclass
from typing import Literal, Sequence

from llama_index.core import VectorStoreIndex

from backend.core.contracts import MarkdownChunk
from backend.core.documents import PreparedSourceSnapshot
from backend.loaders.markdown_source import MarkdownDocument
from backend.persistence.repository import IngestionRepository, IndexState
from backend.vector_store.chroma_store import ChromaDocumentStore, CollectionIdentity
from backend.workflows.legacy_projection import to_markdown_chunk, to_markdown_document
from backend.workflows.llamaindex_nodes import markdown_chunk_to_text_node


@dataclass(frozen=True)
class IndexDocumentResult:
    """Safe synchronous outcome returned to the future API boundary."""

    status: Literal["indexed", "unchanged"]
    chunk_count: int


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
    document: MarkdownDocument,
    chunks: Sequence[MarkdownChunk],
    identity: CollectionIdentity,
    repository: IngestionRepository,
    vector_store: ChromaDocumentStore,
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



def index_prepared_source(
    *,
    snapshot: PreparedSourceSnapshot,
    identity: CollectionIdentity,
    repository: IngestionRepository,
    vector_store: ChromaDocumentStore,
    index: "VectorStoreIndex",
) -> tuple[IndexDocumentResult, ...]:
    """Publish every prepared document in ``snapshot`` through the direct publisher.

    The snapshot is the sole parse/chunk input: each ``PreparedDocument`` is
    projected to its legacy ``(MarkdownDocument, MarkdownChunk)`` shape and
    delegated to ``index_document``. No source reload, re-parse or re-chunk
    happens here (design.md ``Workflow and Publication``: direct and graph
    publishers receive the same aggregate and may derive storage-specific
    records but cannot alter text, identity or provenance). The legacy
    ``index_document`` helper remains the single write/retry boundary.
    """
    results: list[IndexDocumentResult] = []
    for prepared in snapshot.prepared_documents:
        document = to_markdown_document(prepared, source=snapshot.source)
        chunks = [to_markdown_chunk(chunk) for chunk in prepared.chunks]
        results.append(
            index_document(
                document=document,
                chunks=chunks,
                identity=identity,
                repository=repository,
                vector_store=vector_store,
                index=index,
            )
        )
    return tuple(results)
