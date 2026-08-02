"""Application workflow for the local single-file Markdown library."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING, List, Protocol

from backend.core.documents import ChunkProjection, ParseDiagnostic, PreparedSourceSnapshot
from backend.core.graph import DEFAULT_WORKSPACE_ID
from backend.loaders import markdown_source
from backend.loaders.document_source import (
    DOCUMENT_FORMAT_POLICIES,
    MARKDOWN_POLICY,
    policy_for_file_name,
    resolve_document_path,
    validate_document_name,
    validate_media_type,
)
from backend.loaders.source_file import (
    derive_document_id,
    derive_source_id,
    source_file_from_content,
)
from backend.persistence.graph_repository import (
    AsyncDocumentRecord,
    AsyncGraphRepository,
    SourceSummary,
)
from backend.workflows.graph_indexing import GraphIndexingResult
from backend.workflows.source_ingestion import IngestionService

if TYPE_CHECKING:
    from llama_index.core import VectorStoreIndex

    from backend.core.contracts import CollectionIdentity
    from backend.persistence.repository import DocumentRecord, DocumentRepository
    from backend.vector_store.contracts import DocumentVectorStore
    from backend.workflows.document_indexing import IndexDocumentResult


GraphIndexer = Callable[..., Awaitable[GraphIndexingResult]]
SourceIndexer = Callable[
    [PreparedSourceSnapshot, bool],
    Awaitable[tuple[GraphIndexingResult, ...]],
]


class _LegacyChunker(Protocol):
    @property
    def policy_version(self) -> str: ...

    def chunk(self, document: object) -> Sequence[ChunkProjection]: ...


class DocumentConflictError(RuntimeError):
    """Raised when an upload would overwrite an existing source."""


@dataclass(frozen=True)
class DocumentSummary:
    document_id: str
    file_name: str
    status: str
    chunk_count: int
    updated_at: str | None
    content_hash: str | None
    error_code: str | None
    media_type: str = "text/markdown"
    has_warnings: bool = False


@dataclass(frozen=True)
class DocumentDetail:
    summary: DocumentSummary
    chunks: tuple[dict[str, object], ...]
    diagnostics: tuple[dict[str, object], ...] = ()


class DocumentLibrary:
    def __init__(
        self,
        *,
        repository: DocumentRepository | None = None,
        vector_store: "DocumentVectorStore | None" = None,
        identity: "CollectionIdentity | None" = None,
        index: "VectorStoreIndex | None" = None,
        chunker: _LegacyChunker | None = None,
        graph_indexer: GraphIndexer | None = None,
        async_repository: AsyncGraphRepository | None = None,
        workspace_id: str = DEFAULT_WORKSPACE_ID,
        ingestion_service: IngestionService | None = None,
        source_indexer: SourceIndexer | None = None,
    ) -> None:
        self._repository = repository
        self._ingestion_service = ingestion_service
        self._vector_store = vector_store
        self._identity = identity
        self._index = index
        self._chunker = chunker
        self._graph_indexer = graph_indexer
        self._source_indexer = source_indexer
        self._async_repository = async_repository
        self._workspace_id = workspace_id

    @staticmethod
    def _document_id(file_name: str, workspace_id: str = DEFAULT_WORKSPACE_ID) -> str:
        return derive_document_id(workspace_id=workspace_id, file_name=file_name)

    def _summary(
        self,
        file_name: str,
        record: DocumentRecord | AsyncDocumentRecord | SourceSummary | None,
    ) -> DocumentSummary:
        document_id = self._document_id(
            file_name,
            getattr(self, "_workspace_id", DEFAULT_WORKSPACE_ID),
        )
        record_document_id = getattr(record, "document_id", None)
        if isinstance(record_document_id, str):
            document_id = record_document_id
        return DocumentSummary(
            document_id=document_id,
            file_name=file_name,
            status=record.status if record else "not_indexed",
            chunk_count=record.chunk_count if record else 0,
            updated_at=record.updated_at.isoformat() if record else None,
            content_hash=(record.content_hash if record is not None else None),
            error_code=record.error_code if record else None,
            media_type=(
                record.media_type
                if isinstance(record, SourceSummary)
                else policy_for_file_name(file_name).media_type
            ),
            has_warnings=(record.has_warnings if isinstance(record, SourceSummary) else False),
        )

    def _document_root(self) -> Path:
        root = markdown_source.MVP_DOCUMENT_DIRECTORY
        if self._workspace_id == DEFAULT_WORKSPACE_ID:
            return root
        return root / sha256(self._workspace_id.encode("utf-8")).hexdigest()[:16]

    def list(self) -> List[DocumentSummary]:
        repository = self._repository
        if repository is None:
            raise RuntimeError("The legacy synchronous document repository is unavailable.")
        root = self._document_root()
        root.mkdir(parents=True, exist_ok=True)
        records = {record.source_path: record for record in repository.list_documents()}
        supported_extensions = {policy.extension for policy in DOCUMENT_FORMAT_POLICIES}
        names = sorted(
            path.name
            for path in root.iterdir()
            if path.is_file() and path.suffix.casefold() in supported_extensions
        )
        if self._workspace_id != DEFAULT_WORKSPACE_ID:
            names = [name for name in names if name in records]
        return [self._summary(name, records.get(name)) for name in names]

    async def list_async(self) -> List[DocumentSummary]:
        async_repository = getattr(self, "_async_repository", None)
        if async_repository is None:
            return await asyncio.to_thread(self.list)
        root = self._document_root()
        root.mkdir(parents=True, exist_ok=True)
        if getattr(self, "_source_indexer", None) is not None:
            records = {
                record.relative_path: record for record in await async_repository.list_sources()
            }
        else:
            records = {
                record.source_path: record for record in await async_repository.list_documents()
            }
        supported_extensions = {policy.extension for policy in DOCUMENT_FORMAT_POLICIES}
        names = sorted(
            path.name
            for path in root.iterdir()
            if path.is_file() and path.suffix.casefold() in supported_extensions
        )
        failed_ingestions = await async_repository.failed_ingestion_errors()
        summaries: list[DocumentSummary] = []
        for name in names:
            summary = self._summary(name, records.get(name))
            # A failed upload-ingestion job surfaces on the newest upload even
            # when no publication record exists yet, so the user sees "failed"
            # plus the stable error code instead of a silent "not_indexed".
            ingestion_error = failed_ingestions.get(name)
            if (
                ingestion_error is not None
                and summary.error_code is None
                and summary.status in {"not_indexed", "failed"}
            ):
                summary = replace(summary, status="failed", error_code=ingestion_error)
            summaries.append(summary)
        return summaries

    def upload(
        self,
        *,
        file_name: str,
        content: bytes,
        media_type: str | None = None,
    ) -> DocumentSummary:
        validate_document_name(file_name)
        policy = (
            validate_media_type(file_name, media_type)
            if media_type is not None
            else policy_for_file_name(file_name)
        )
        source = source_file_from_content(
            file_name=file_name,
            content=content,
            workspace_id=self._workspace_id,
        )
        if policy is not MARKDOWN_POLICY:
            ingestion = self._ingestion_service
            if ingestion is None:
                raise RuntimeError("The unified ingestion service is unavailable.")
            ingestion.validate_source(source)
        root = self._document_root()
        root.mkdir(parents=True, exist_ok=True)
        target = root / file_name
        if target.exists():
            raise DocumentConflictError("A document with this filename already exists.")
        temporary = root / f".{file_name}.upload"
        try:
            temporary.write_bytes(content)
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)
        return self._summary(file_name, None)

    async def upload_async(
        self,
        *,
        file_name: str,
        content: bytes,
        media_type: str | None = None,
    ) -> DocumentSummary:
        """Upload, then queue asynchronous ingestion when the async stack exists."""
        summary = self.upload(file_name=file_name, content=content, media_type=media_type)
        async_repository = getattr(self, "_async_repository", None)
        if async_repository is not None:
            from uuid import uuid4

            await async_repository.enqueue_ingestion(
                file_name=file_name,
                job_id=uuid4().hex,
            )
        return summary

    def _file_name(self, document_id: str) -> str:
        for summary in self.list():
            if summary.document_id == document_id:
                return summary.file_name
        raise markdown_source.DocumentNotFoundError("The requested document does not exist.")

    def detail(self, document_id: str) -> DocumentDetail:
        repository = self._repository
        if repository is None:
            raise RuntimeError("The legacy synchronous document repository is unavailable.")
        file_name = self._file_name(document_id)
        record = repository.get_record(document_id)
        ingestion = self._ingestion_service
        if ingestion is not None:
            snapshot = ingestion.prepare(file_name)
            chunks = self._chunks_from_snapshot(snapshot, document_id=document_id)
            return DocumentDetail(
                self._summary(file_name, record),
                chunks,
                tuple(self._diagnostic_detail(item) for item in snapshot.diagnostics),
            )
        chunker = self._chunker
        if chunker is None:
            raise RuntimeError("The legacy Markdown chunker is unavailable.")
        document = markdown_source.read_markdown_document(
            file_name=file_name, root=self._document_root()
        )
        chunks = tuple(self._chunk_detail(chunk) for chunk in chunker.chunk(document))
        return DocumentDetail(self._summary(file_name, record), chunks)

    def index_document(self, document_id: str) -> IndexDocumentResult:
        from backend.workflows.document_indexing import index_document

        if (
            self._repository is None
            or self._vector_store is None
            or self._identity is None
            or self._index is None
            or self._chunker is None
        ):
            raise RuntimeError("The legacy direct-indexing dependencies are unavailable.")
        file_name = self._file_name(document_id)
        document = markdown_source.read_markdown_document(
            file_name=file_name, root=self._document_root()
        )
        return index_document(
            document=document,
            chunks=self._chunker.chunk(document),
            identity=self._identity,
            repository=self._repository,
            vector_store=self._vector_store,
            index=self._index,
        )

    async def index_document_async(
        self, document_id: str
    ) -> IndexDocumentResult | GraphIndexingResult:
        """Use fenced graph publication when the async graph stack is configured."""
        source_indexer = getattr(self, "_source_indexer", None)
        ingestion = self._ingestion_service
        if source_indexer is not None and ingestion is not None:
            file_name = await self._file_name_async(document_id)
            snapshot = await asyncio.to_thread(ingestion.prepare, file_name)
            results = await source_indexer(snapshot, False)
            matching = next(
                (result for result in results if result.document_id == document_id),
                None,
            )
            if matching is not None:
                return matching
            if len(results) == 1 and len(snapshot.prepared_documents) == 1:
                return replace(results[0], document_id=document_id)
            return GraphIndexingResult(document_id, None, "indexed", 0, 0, 0)
        graph_indexer = getattr(self, "_graph_indexer", None)
        if graph_indexer is None:
            return await asyncio.to_thread(self.index_document, document_id)
        chunker = self._chunker
        if chunker is None:
            raise RuntimeError("The legacy Markdown chunker is unavailable.")
        file_name = await self._file_name_async(document_id)
        document = markdown_source.read_markdown_document(
            file_name=file_name, root=self._document_root()
        )
        document = replace(document, document_id=document_id)
        chunks = chunker.chunk(document)
        return await graph_indexer(document, chunks, False, chunker.policy_version)

    def delete(self, document_id: str) -> None:
        if self._repository is None or self._vector_store is None:
            raise RuntimeError("The legacy deletion dependencies are unavailable.")
        file_name = self._file_name(document_id)
        path: Path = resolve_document_path(file_name=file_name, root=self._document_root())
        self._vector_store.delete_document(document_id=document_id)
        self._repository.delete_document(document_id)
        path.unlink()

    async def detail_async(self, document_id: str) -> DocumentDetail:
        async_repository = getattr(self, "_async_repository", None)
        if async_repository is None:
            return await asyncio.to_thread(self.detail, document_id)
        file_name = await self._file_name_async(document_id)
        ingestion = self._ingestion_service
        if ingestion is not None and getattr(self, "_source_indexer", None) is not None:
            snapshot = await asyncio.to_thread(ingestion.prepare, file_name)
            record = await async_repository.get_source_summary(snapshot.source.source_id)
            chunks = self._chunks_from_snapshot(
                snapshot,
                document_id=document_id,
            )
            diagnostics_reader = getattr(async_repository, "active_source_diagnostics", None)
            diagnostics = (
                await diagnostics_reader(snapshot.source.source_id)
                if callable(diagnostics_reader)
                else snapshot.diagnostics
            )
            return DocumentDetail(
                self._summary(file_name, record),
                chunks,
                tuple(self._diagnostic_detail(item) for item in diagnostics),
            )
        record = await async_repository.get_document_record(document_id)
        if ingestion is not None:
            snapshot = await asyncio.to_thread(ingestion.prepare, file_name)
            chunks = self._chunks_from_snapshot(snapshot, document_id=document_id)
            return DocumentDetail(
                self._summary(file_name, record),
                chunks,
                tuple(self._diagnostic_detail(item) for item in snapshot.diagnostics),
            )
        chunker = self._chunker
        if chunker is None:
            raise RuntimeError("The legacy Markdown chunker is unavailable.")
        document = markdown_source.read_markdown_document(
            file_name=file_name, root=self._document_root()
        )
        document = replace(document, document_id=document_id)
        chunks = tuple(self._chunk_detail(chunk) for chunk in chunker.chunk(document))
        return DocumentDetail(self._summary(file_name, record), chunks)

    def _chunks_from_snapshot(
        self, snapshot: PreparedSourceSnapshot, *, document_id: str
    ) -> tuple[dict[str, object], ...]:
        """Project the prepared snapshot chunks for one logical document.

        Detail must not reload, re-parse or re-chunk the source: the shared
        ``IngestionService.prepare`` already did all three once, so the chunk
        instances come straight from the snapshot and are projected only into
        the unchanged detail DTO fields.
        """
        prepared = next(
            (p for p in snapshot.prepared_documents if p.document.document_id == document_id),
            None,
        )
        if (
            prepared is None
            and len(snapshot.prepared_documents) == 1
            and document_id == self._document_id(snapshot.source.file_name, self._workspace_id)
        ):
            prepared = snapshot.prepared_documents[0]
        if prepared is None:
            raise markdown_source.DocumentNotFoundError("The requested document does not exist.")
        return tuple(self._chunk_detail(chunk) for chunk in prepared.chunks)

    async def _file_name_async(self, document_id: str) -> str:
        for summary in await self.list_async():
            if summary.document_id == document_id:
                return summary.file_name
        raise markdown_source.DocumentNotFoundError("The requested document does not exist.")

    async def source_id_for_document(self, document_id: str) -> str:
        """Map the legacy one-document API identity to its source owner."""
        file_name = await self._file_name_async(document_id)
        return derive_source_id(
            workspace_id=self._workspace_id,
            relative_path=file_name,
        )

    async def delete_async(self, document_id: str) -> None:
        """Publish a tombstone before removing the one explicit source file."""
        source_indexer = getattr(self, "_source_indexer", None)
        ingestion = self._ingestion_service
        if source_indexer is not None and ingestion is not None:
            file_name = await self._file_name_async(document_id)
            snapshot = await asyncio.to_thread(ingestion.prepare, file_name)
            await source_indexer(snapshot, True)
            source_path = resolve_document_path(file_name=file_name, root=self._document_root())
            source_path.unlink()
            return
        graph_indexer = getattr(self, "_graph_indexer", None)
        if graph_indexer is None:
            await asyncio.to_thread(self.delete, document_id)
            return
        file_name = await self._file_name_async(document_id)
        chunker = self._chunker
        if chunker is None:
            raise RuntimeError("The legacy Markdown chunker is unavailable.")
        document = markdown_source.read_markdown_document(
            file_name=file_name, root=self._document_root()
        )
        document = replace(document, document_id=document_id)
        await graph_indexer(document, (), True, chunker.policy_version)
        path: Path = markdown_source.resolve_markdown_path(
            file_name=file_name, root=self._document_root()
        )
        path.unlink()

    @staticmethod
    def _chunk_detail(chunk: ChunkProjection) -> dict[str, object]:
        detail: dict[str, object] = {
            "chunk_id": chunk.chunk_id,
            "chunk_index": chunk.chunk_index,
            "text": chunk.text,
            "token_count": chunk.token_count,
            "heading_path": list(chunk.heading_path),
            "start_offset": chunk.start_offset,
            "end_offset": chunk.end_offset,
            "chunking_policy_version": chunk.chunking_policy_version,
        }
        spans = getattr(chunk, "spans", ())
        detail["spans"] = [
            {
                "relative_locator": span.relative_locator,
                "page_number": span.page_number,
                "row_number": span.row_number,
                "start_offset": span.start_offset,
                "end_offset": span.end_offset,
                "offset_basis": span.offset_basis,
            }
            for span in spans
        ]
        return detail

    @staticmethod
    def _diagnostic_detail(diagnostic: ParseDiagnostic) -> dict[str, object]:
        return {
            "code": diagnostic.code,
            "severity": diagnostic.severity,
            "relative_locator": diagnostic.relative_locator,
            "page_number": diagnostic.page_number,
            "row_number": diagnostic.row_number,
        }
