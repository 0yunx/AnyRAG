"""Application workflow for the local single-file Markdown library."""

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from llama_index.core import VectorStoreIndex

from backend.chunkers.markdown_chunker import chunk_markdown
from backend.core.contracts import MarkdownChunk
from backend.loaders import markdown_source
from backend.loaders.markdown_source import MAX_MARKDOWN_BYTES, MarkdownDocument
from backend.persistence.repository import DocumentRecord, DocumentRepository
from backend.vector_store.chroma_store import ChromaDocumentStore, CollectionIdentity
from backend.workflows.document_indexing import IndexDocumentResult, index_document
from backend.workflows.graph_indexing import GraphIndexingResult

GraphIndexer = Callable[
    [MarkdownDocument, Sequence[MarkdownChunk], bool], Awaitable[GraphIndexingResult]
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
        identity: CollectionIdentity, index: VectorStoreIndex,
        graph_indexer: GraphIndexer | None = None,
    ) -> None:
        self._repository = repository
        self._vector_store = vector_store
        self._identity = identity
        self._index = index
        self._graph_indexer = graph_indexer

    @staticmethod
    def _document_id(file_name: str) -> str:
        return sha256(file_name.encode("utf-8")).hexdigest()

    @staticmethod
    def _summary(file_name: str, record: DocumentRecord | None) -> DocumentSummary:
        return DocumentSummary(
            document_id=DocumentLibrary._document_id(file_name),
            file_name=file_name,
            status=record.status if record else "not_indexed",
            chunk_count=record.chunk_count if record else 0,
            updated_at=record.updated_at.isoformat() if record else None,
            content_hash=record.content_hash if record else None,
            error_code=record.error_code if record else None,
        )

    def list(self) -> list[DocumentSummary]:
        root = markdown_source.MVP_DOCUMENT_DIRECTORY
        root.mkdir(parents=True, exist_ok=True)
        records = {record.source_path: record for record in self._repository.list_documents()}
        names = sorted(path.name for path in root.iterdir() if path.is_file() and path.suffix.lower() == ".md")
        return [self._summary(name, records.get(name)) for name in names]

    def upload(self, *, file_name: str, content: bytes) -> DocumentSummary:
        markdown_source.validate_markdown_name(file_name)
        if len(content) > MAX_MARKDOWN_BYTES:
            raise DocumentSizeError("The Markdown document exceeds the 2 MiB limit.")
        try:
            text = content.decode("utf-8")
        except UnicodeDecodeError as error:
            raise markdown_source.DocumentEncodingError("The document must be valid UTF-8.") from error
        root = markdown_source.MVP_DOCUMENT_DIRECTORY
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
        document = markdown_source.read_markdown_document(file_name=file_name)
        chunks = tuple(
            {"chunk_id": chunk.chunk_id, "chunk_index": chunk.chunk_index, "text": chunk.text}
            for chunk in chunk_markdown(document=document)
        )
        return DocumentDetail(
            self._summary(file_name, self._repository.get_record(document_id)), chunks
        )

    def index_document(self, document_id: str) -> IndexDocumentResult:
        file_name = self._file_name(document_id)
        document = markdown_source.read_markdown_document(file_name=file_name)
        return index_document(
            document=document, chunks=chunk_markdown(document=document), identity=self._identity,
            repository=self._repository, vector_store=self._vector_store, index=self._index,
        )

    async def index_document_async(
        self, document_id: str
    ) -> IndexDocumentResult | GraphIndexingResult:
        """Use fenced graph publication when the async graph stack is configured."""
        graph_indexer = getattr(self, "_graph_indexer", None)
        if graph_indexer is None:
            return await asyncio.to_thread(self.index_document, document_id)
        file_name = self._file_name(document_id)
        document = markdown_source.read_markdown_document(file_name=file_name)
        chunks = chunk_markdown(document=document)
        return await graph_indexer(document, chunks, False)

    def delete(self, document_id: str) -> None:
        file_name = self._file_name(document_id)
        path: Path = markdown_source.resolve_markdown_path(file_name=file_name)
        self._vector_store.delete_document(document_id=document_id)
        self._repository.delete_document(document_id)
        path.unlink()

    async def delete_async(self, document_id: str) -> None:
        """Publish a tombstone before removing the one explicit source file."""
        graph_indexer = getattr(self, "_graph_indexer", None)
        if graph_indexer is None:
            await asyncio.to_thread(self.delete, document_id)
            return
        file_name = self._file_name(document_id)
        document = markdown_source.read_markdown_document(file_name=file_name)
        await graph_indexer(document, (), True)
        path: Path = markdown_source.resolve_markdown_path(file_name=file_name)
        path.unlink()
