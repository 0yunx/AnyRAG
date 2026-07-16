"""Explicit LlamaIndex index construction for injected project dependencies."""

from llama_index.core import StorageContext, VectorStoreIndex
from llama_index.core.base.embeddings.base import BaseEmbedding
from llama_index.core.vector_stores.types import BasePydanticVectorStore


def create_storage_context(*, vector_store: BasePydanticVectorStore) -> StorageContext:
    """Build context from the caller-owned vector-store adapter only."""
    # This avoids implicit local stores and keeps concrete Chroma creation outside workflows.
    return StorageContext.from_defaults(vector_store=vector_store)


def create_vector_index(
    *, storage_context: StorageContext, embed_model: BaseEmbedding
) -> VectorStoreIndex:
    """Create an empty index; future ingestion inserts only project-mapped nodes."""
    # Explicit injection prevents request-scoped global Settings mutation.
    return VectorStoreIndex(nodes=[], storage_context=storage_context, embed_model=embed_model)
