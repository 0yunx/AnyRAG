"""Upload-driven asynchronous ingestion pipeline backed by SQL job state.

One process-internal asyncio coordinator claims persisted ``ingestion_jobs``
rows, prepares the source (parse + chunk in a worker thread), then runs the
existing source publication pipeline. Crash recovery requeues interrupted
``processing`` jobs at startup; idempotency comes from the publication
pipeline's unchanged/lease semantics.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from uuid import uuid4

from backend.core.documents import DocumentParseError, PreparedSourceSnapshot
from backend.loaders.document_source import (
    DocumentNotFoundError,
    DocumentReadError,
    UnsupportedDocumentTypeError,
)
from backend.parsers.registry import RegistryError
from backend.persistence.graph_repository import (
    AsyncGraphRepository,
    GraphMetadataStoreError,
    StaleFencingTokenError,
)
from backend.workflows.graph_indexing import GraphIndexingResult
from backend.workflows.source_ingestion import IngestionService

_logger = logging.getLogger(__name__)

SourceIndexer = Callable[
    [PreparedSourceSnapshot, bool],
    Awaitable[tuple[GraphIndexingResult, ...]],
]


class IngestionCoordinator:
    """Advance upload-ingestion jobs with bounded concurrency."""

    worker_kind = "ingestion"

    def __init__(
        self,
        *,
        repository: AsyncGraphRepository,
        ingestion_service: IngestionService,
        source_indexer: SourceIndexer,
        worker_id: str | None = None,
        concurrency: int = 2,
        poll_interval_seconds: float = 1.0,
    ) -> None:
        if concurrency < 1 or poll_interval_seconds <= 0:
            raise ValueError("Ingestion worker limits must be positive.")
        self._repository = repository
        self._ingestion = ingestion_service
        self._source_indexer = source_indexer
        self._worker_id = worker_id or uuid4().hex
        self._concurrency = concurrency
        self._poll_interval_seconds = poll_interval_seconds
        self._stop = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._active_tasks: set[asyncio.Task[None]] = set()

    async def start(self) -> None:
        """Requeue interrupted jobs from a previous process, then start the loop."""
        requeued = await self._repository.requeue_stale_ingestions()
        if requeued:
            _logger.info("requeued %s interrupted ingestion job(s)", requeued)
        if self._task is None:
            self._task = asyncio.create_task(self._loop())

    async def aclose(self) -> None:
        self._stop.set()
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        if self._active_tasks:
            for task in self._active_tasks:
                task.cancel()
            await asyncio.gather(*self._active_tasks, return_exceptions=True)
            self._active_tasks.clear()

    async def run_once(self) -> int:
        """Claim and process one bounded batch; returns the claimed job count."""
        claims = await self._repository.claim_ingestion_jobs(
            limit=self._concurrency,
            claim_token=self._worker_id,
        )
        results = await asyncio.gather(
            *(self._process(claim) for claim in claims), return_exceptions=True
        )
        for result in results:
            if isinstance(result, Exception) and not isinstance(
                result, asyncio.CancelledError
            ):
                _logger.warning("ingestion job crashed unexpectedly: %s", result)
        return len(claims)

    async def _loop(self) -> None:
        try:
            while not self._stop.is_set():
                try:
                    claimed = await self.run_once()
                except GraphMetadataStoreError as error:
                    _logger.warning("ingestion claim failed: %s", error)
                    claimed = 0
                if claimed == 0:
                    try:
                        await asyncio.wait_for(
                            self._stop.wait(), timeout=self._poll_interval_seconds
                        )
                    except asyncio.TimeoutError:
                        pass
        except asyncio.CancelledError:
            raise

    async def _process(self, claim: object) -> None:
        file_name = getattr(claim, "file_name")
        job_id = getattr(claim, "job_id")
        claim_token = getattr(claim, "claim_token")
        try:
            snapshot = await asyncio.to_thread(self._ingestion.prepare, file_name)
            await self._source_indexer(snapshot, False)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            error_code = self._safe_error_code(error)
            try:
                await self._repository.fail_ingestion(
                    job_id=job_id, claim_token=claim_token, error_code=error_code
                )
            except StaleFencingTokenError:
                _logger.warning("stale ingestion failure ignored: job=%s", job_id)
            return
        try:
            await self._repository.complete_ingestion(
                job_id=job_id, claim_token=claim_token
            )
        except StaleFencingTokenError:
            _logger.warning("stale ingestion completion ignored: job=%s", job_id)

    @staticmethod
    def _safe_error_code(error: Exception) -> str:
        if isinstance(error, DocumentParseError):
            return error.code
        if isinstance(error, UnsupportedDocumentTypeError):
            return "UNSUPPORTED_DOCUMENT_TYPE"
        if isinstance(error, DocumentNotFoundError):
            return "document_not_found"
        if isinstance(error, (RegistryError, DocumentReadError)):
            return "source_unavailable"
        return "ingestion_failed"
