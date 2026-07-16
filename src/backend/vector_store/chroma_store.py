"""Create the single local Chroma collection used by the MVP."""

from dataclasses import dataclass
from typing import Protocol

import chromadb
from llama_index.vector_stores.chroma import ChromaVectorStore

from backend.composition import EmbeddingSettings, StorageSettings
from backend.core.contracts import CHUNKING_POLICY_VERSION, EMBEDDING_DIMENSION, MVP_EMBEDDING_MODEL

COLLECTION_NAME = "anyrag_markdown_bge_m3_v1"
EMBEDDING_PROTOCOL = "openai-compatible-v1"


class CollectionCompatibilityError(ValueError):
    """Raised when existing vectors cannot safely share the MVP collection."""


class VectorStoreError(RuntimeError):
    """Base failure for persistent Chroma operations."""


@dataclass(frozen=True)
class CollectionIdentity:
    """Every collection metadata field that determines vector compatibility."""

    name: str = COLLECTION_NAME
    embedding_protocol: str = EMBEDDING_PROTOCOL
    embedding_model: str = MVP_EMBEDDING_MODEL
    embedding_dimension: int = EMBEDDING_DIMENSION
    chunking_policy_version: str = CHUNKING_POLICY_VERSION

    def metadata(self) -> dict[str, str | int]:
        return {
            "embedding_protocol": self.embedding_protocol,
            "embedding_model": self.embedding_model,
            "embedding_dimension": self.embedding_dimension,
            "chunking_policy_version": self.chunking_policy_version,
        }


class ChromaDocumentStore(Protocol):
    """Workflow port; raw Chroma collection access stays inside this module."""

    def delete_document(self, *, document_id: str) -> None: ...

    def as_llamaindex_store(self) -> ChromaVectorStore: ...


@dataclass(frozen=True)
class ChromaStore:
    """Added narrow wrapper: only vector_store owns the raw Chroma client."""

    client: chromadb.ClientAPI
    collection: chromadb.Collection

    def delete_document(self, *, document_id: str) -> None:
        try:
            self.collection.delete(where={"document_id": document_id})
        except Exception as error:
            raise VectorStoreError("Chroma could not delete the document vectors.") from error

    def as_llamaindex_store(self) -> ChromaVectorStore:
        try:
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
        client = chromadb.PersistentClient(path=str(storage.chroma_persist_directory))
        collection = client.get_or_create_collection(identity.name, metadata=metadata)
    except Exception as error:
        raise VectorStoreError("Chroma persistence is unavailable.") from error
    if collection.metadata != metadata:
        raise CollectionCompatibilityError("Existing Chroma collection metadata is incompatible.")
    return ChromaStore(client, collection)
