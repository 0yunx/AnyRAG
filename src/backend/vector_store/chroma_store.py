"""Create the single local Chroma collection used by the MVP."""

from dataclasses import dataclass
from typing import Any, Protocol

from backend.composition import EmbeddingSettings, StorageSettings
from backend.core.contracts import CollectionIdentity

COLLECTION_NAME = CollectionIdentity().name
EMBEDDING_PROTOCOL = CollectionIdentity().embedding_protocol


class CollectionCompatibilityError(ValueError):
    """Raised when existing vectors cannot safely share the MVP collection."""


class VectorStoreError(RuntimeError):
    """Base failure for persistent Chroma operations."""


class ChromaDocumentStore(Protocol):
    """Workflow port; raw Chroma collection access stays inside this module."""

    def delete_document(self, *, document_id: str) -> None: ...

    def as_llamaindex_store(self) -> Any: ...


@dataclass(frozen=True)
class ChromaStore:
    """Added narrow wrapper: only vector_store owns the raw Chroma client."""

    client: Any
    collection: Any

    def delete_document(self, *, document_id: str) -> None:
        try:
            self.collection.delete(where={"document_id": document_id})
        except Exception as error:
            raise VectorStoreError("Chroma could not delete the document vectors.") from error

    def as_llamaindex_store(self) -> Any:
        try:
            from llama_index.vector_stores.chroma import ChromaVectorStore

            return ChromaVectorStore(chroma_collection=self.collection)
        except Exception as error:
            raise VectorStoreError("Chroma could not provide a LlamaIndex adapter.") from error


def build_chroma_store(
    *, embedding: EmbeddingSettings, storage: StorageSettings, identity: CollectionIdentity
) -> ChromaDocumentStore:
    """Open configured persistence and validate model/dimension collection metadata."""
    if embedding.model != identity.embedding_model:
        raise CollectionCompatibilityError("Configured embedding model differs from the collection identity.")
    metadata = identity.metadata()
    try:
        import chromadb

        client = chromadb.PersistentClient(path=str(storage.chroma_persist_directory))
        collection = client.get_or_create_collection(identity.name, metadata=metadata)
    except Exception as error:
        raise VectorStoreError("Chroma persistence is unavailable.") from error
    if collection.metadata != metadata:
        raise CollectionCompatibilityError("Existing Chroma collection metadata is incompatible.")
    return ChromaStore(client, collection)
