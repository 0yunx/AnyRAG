"""Application workflow for the local single-file Markdown library."""

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import Path
from typing import List

from llama_index.core import VectorStoreIndex

from backend.chunkers.markdown_chunker import MarkdownChunker
from backend.core.contracts import MarkdownChunk
from backend.core.graph import DEFAULT_WORKSPACE_ID
from backend.loaders import markdown_source
from backend.loaders.markdown_source import MAX_MARKDOWN_BYTES, MarkdownDocument
from backend.persistence.graph_repository import AsyncDocumentRecord, AsyncGraphRepository
from backend.persistence.repository import DocumentRecord, DocumentRepository
from backend.vector_store.chroma_store import ChromaDocumentStore, CollectionIdentity
from backend.core.documents import PreparedSourceSnapshot
from backend.workflows.document_indexing import IndexDocumentResult, index_document
from backend.workflows.graph_indexing import GraphIndexingResult
from backend.workflows.legacy_projection import to_markdown_chunk
from backend.workflows.source_ingestion import IngestionService

GraphIndexer = Callable[
    [MarkdownDocument, Sequence[MarkdownChunk], bool, str], Awaitable[GraphIndexingResult]
]


class DocumentConflictError(RuntimeError):
    """Raised when an upload would overwrite an existing source."""


class DocumentSizeError(ValueError):
    """Raised when one uploaded Markdown file exceeds the local limit."""


@dataclass(frozen=True)
class DocumentSummary:
    document_id: str
    file_name: str
    status: str
    chunk_count: int
    updated_at: str | None
    content_hash: str | None
    error_code: str | None


@dataclass(frozen=True)
class DocumentDetail:
    summary: DocumentSummary
    chunks: tuple[dict[str, object], ...]


class DocumentLibrary:
    def __init__(
        self, *, repository: DocumentRepository, vector_store: ChromaDocumentStore,
        identity: CollectionIdentity, index: VectorStoreIndex, chunker: MarkdownChunker,
        graph_indexer: GraphIndexer | None = None,
        async_repository: AsyncGraphRepository | None = None,
        workspace_id: str = DEFAULT_WORKSPACE_ID,
        ingestion_service: IngestionService | None = None,
    ) -> None:
        self._repository = repository
        self._ingestion_service = ingestion_service
        self._vector_store = vector_store
        self._identity = identity
        self._index = index
        self._chunker = chunker
        self._graph_indexer = graph_indexer
        self._async_repository = async_repository
        self._workspace_id = workspace_id

    @staticmethod
    def _document_id(
        file_name: str, workspace_id: str = DEFAULT_WORKSPACE_ID
    ) -> str:
        seed = file_name if workspace_id == DEFAULT_WORKSPACE_ID else f"{workspace_id}\0{file_name}"
        return sha256(seed.encode("utf-8")).hexdigest()

    def _summary(
        self,
        file_name: str,
        record: DocumentRecord | AsyncDocumentRecord | None,
    ) -> DocumentSummary:
        return DocumentSummary(
            document_id=(
                record.document_id
                if record is not None
                else self._document_id(
                    file_name,
                    getattr(self, "_workspace_id", DEFAULT_WORKSPACE_ID),
                )
            ),
            file_name=file_name,
            status=record.status if record else "not_indexed",
            chunk_count=record.chunk_count if record else 0,
            updated_at=record.updated_at.isoformat() if record else None,
            content_hash=record.content_hash if record else None,
            error_code=record.error_code if record else None,
        )

    def _document_root(self) -> Path:
        root = markdown_source.MVP_DOCUMENT_DIRECTORY
        if self._workspace_id == DEFAULT_WORKSPACE_ID:
            return root
        return root / sha256(self._workspace_id.encode("utf-8")).hexdigest()[:16]

    def list(self) -> List[DocumentSummary]:
        root = self._document_root()
        root.mkdir(parents=True, exist_ok=True)
        records = {record.source_path: record for record in self._repository.list_documents()}
        names = sorted(path.name for path in root.iterdir() if path.is_file() and path.suffix.lower() == ".md")
        if self._workspace_id != DEFAULT_WORKSPACE_ID:
            names = [name for name in names if name in records]
        return [self._summary(name, records.get(name)) for name in names]

    async def list_async(self) -> List[DocumentSummary]:
        async_repository = getattr(self, "_async_repository", None)
        if async_repository is None:
            return await asyncio.to_thread(self.list)
        root = self._document_root()
        root.mkdir(parents=True, exist_ok=True)
        records = {
            record.source_path: record
            for record in await async_repository.list_documents()
        }
        names = sorted(
            path.name
            for path in root.iterdir()
            if path.is_file() and path.suffix.lower() == ".md"
        )
        return [
            self._summary(
                name,
                records.get(name),
            )
            for name in names
        ]

    def upload(self, *, file_name: str, content: bytes) -> DocumentSummary:
        markdown_source.validate_markdown_name(file_name)
        if len(content) > MAX_MARKDOWN_BYTES:
            raise DocumentSizeError("The Markdown document exceeds the 2 MiB limit.")
        try:
            text = content.decode("utf-8")
        except UnicodeDecodeError as error:
            raise markdown_source.DocumentEncodingError("The document must be valid UTF-8.") from error
        root = self._document_root()
        root.mkdir(parents=True, exist_ok=True)
        target = root / file_name
        if target.exists():
            raise DocumentConflictError("A document with this filename already exists.")
        temporary = root / f".{file_name}.upload"
        temporary.write_text(text, encoding="utf-8")
        temporary.replace(target)
        return self._summary(file_name, None)

    def _file_name(self, document_id: str) -> str:
        for summary in self.list():
            if summary.document_id == document_id:
                return summary.file_name
        raise markdown_source.DocumentNotFoundError("The requested document does not exist.")

    def detail(self, document_id: str) -> DocumentDetail:
        file_name = self._file_name(document_id)
        record = self._repository.get_record(document_id)
        ingestion = self._ingestion_service
        if ingestion is not None:
            chunks = self._chunks_from_snapshot(
                ingestion.prepare(file_name), document_id=document_id
            )
            return DocumentDetail(self._summary(file_name, record), chunks)
        document = markdown_source.read_markdown_document(
            file_name=file_name, root=self._document_root()
        )
        chunks = tuple(
            self._chunk_detail(chunk)
            for chunk in self._chunker.chunk(document)
        )
        return DocumentDetail(self._summary(file_name, record), chunks)

    def index_document(self, document_id: str) -> IndexDocumentResult:
        file_name = self._file_name(document_id)
        document = markdown_source.read_markdown_document(
            file_name=file_name, root=self._document_root()
        )
        return index_document(
            document=document, chunks=self._chunker.chunk(document), identity=self._identity,
            repository=self._repository, vector_store=self._vector_store, index=self._index,
        )

    async def index_document_async(
        self, document_id: str
    ) -> IndexDocumentResult | GraphIndexingResult:
        """Use fenced graph publication when the async graph stack is configured."""
        graph_indexer = getattr(self, "_graph_indexer", None)
        if graph_indexer is None:
            return await asyncio.to_thread(self.index_document, document_id)
        file_name = await self._file_name_async(document_id)
        document = markdown_source.read_markdown_document(
            file_name=file_name, root=self._document_root()
        )
        document = replace(document, document_id=document_id)
        chunks = self._chunker.chunk(document)
        return await graph_indexer(document, chunks, False, self._chunker.policy_version)

    def delete(self, document_id: str) -> None:
        file_name = self._file_name(document_id)
        path: Path = markdown_source.resolve_markdown_path(
            file_name=file_name, root=self._document_root()
        )
        self._vector_store.delete_document(document_id=document_id)
        self._repository.delete_document(document_id)
        path.unlink()

    async def detail_async(self, document_id: str) -> DocumentDetail:
        async_repository = getattr(self, "_async_repository", None)
        if async_repository is None:
            return await asyncio.to_thread(self.detail, document_id)
        file_name = await self._file_name_async(document_id)
        record = await async_repository.get_document_record(document_id)
        ingestion = self._ingestion_service
        if ingestion is not None:
            chunks = self._chunks_from_snapshot(
                await asyncio.to_thread(ingestion.prepare, file_name),
                document_id=document_id,
            )
            return DocumentDetail(self._summary(file_name, record), chunks)
        document = markdown_source.read_markdown_document(
            file_name=file_name, root=self._document_root()
        )
        document = replace(document, document_id=document_id)
        chunks = tuple(
            self._chunk_detail(chunk)
            for chunk in self._chunker.chunk(document)
        )
        return DocumentDetail(self._summary(file_name, record), chunks)

    def _chunks_from_snapshot(
        self, snapshot: PreparedSourceSnapshot, *, document_id: str
    ) -> tuple[dict[str, object], ...]:
        """Project the prepared snapshot chunks for one logical document.

        Detail must not reload, re-parse or re-chunk the source: the shared
        ``IngestionService.prepare`` already did all three once, so the chunk
        instances come straight from the snapshot and are projected to the
        legacy ``MarkdownChunk`` shape the detail DTO still emits (staged
        migration per design.md until step 10 removes the legacy boundary).
        """
        prepared = next(
            (p for p in snapshot.prepared_documents
             if p.document.document_id == document_id),
            None,
        )
        if prepared is None:
            raise markdown_source.DocumentNotFoundError(
                "The requested document does not exist."
            )
        return tuple(
            self._chunk_detail(to_markdown_chunk(chunk))
            for chunk in prepared.chunks
        )

    async def _file_name_async(self, document_id: str) -> str:
        for summary in await self.list_async():
            if summary.document_id == document_id:
                return summary.file_name
        raise markdown_source.DocumentNotFoundError("The requested document does not exist.")

    async def delete_async(self, document_id: str) -> None:
        """Publish a tombstone before removing the one explicit source file."""
        graph_indexer = getattr(self, "_graph_indexer", None)
        if graph_indexer is None:
            await asyncio.to_thread(self.delete, document_id)
            return
        file_name = await self._file_name_async(document_id)
        document = markdown_source.read_markdown_document(
            file_name=file_name, root=self._document_root()
        )
        document = replace(document, document_id=document_id)
        await graph_indexer(document, (), True, self._chunker.policy_version)
        path: Path = markdown_source.resolve_markdown_path(
            file_name=file_name, root=self._document_root()
        )
        path.unlink()

    @staticmethod
    def _chunk_detail(chunk: MarkdownChunk) -> dict[str, object]:
        return {
            "chunk_id": chunk.chunk_id,
            "chunk_index": chunk.chunk_index,
            "text": chunk.text,
            "token_count": chunk.token_count,
            "heading_path": list(chunk.heading_path),
            "start_offset": chunk.start_offset,
            "end_offset": chunk.end_offset,
            "chunking_policy_version": chunk.chunking_policy_version,
        }
