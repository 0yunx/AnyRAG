"""Explicit, resumable document reindex jobs driven by SQL state."""

import asyncio
import logging
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from typing import Protocol
from uuid import uuid4

from backend.embeddings.openai_compatible import EmbeddingError
from backend.loaders.markdown_source import DocumentNotFoundError
from backend.persistence.graph_repository import (
    AsyncGraphRepository,
    DocumentLeaseConflictError,
    GraphMetadataStoreError,
    ReindexItemClaim,
    ReindexJobSnapshot,
    StaleFencingTokenError,
)
from backend.persistence.repository import DocumentBusyError, MetadataStoreError
from backend.vector_store.contracts import AsyncVectorStoreError
from backend.workflows.graph_indexing import GraphIndexingError

_logger = logging.getLogger(__name__)


class ReindexDocumentService(Protocol):
    async def list_async(self) -> Sequence[object]: ...

    async def index_document_async(self, document_id: str) -> object: ...


class ReindexCoordinator:
    """Create admin or policy jobs and advance them with bounded concurrency."""

    worker_kind = "reindex"

    def __init__(
        self,
        *,
        repository: AsyncGraphRepository,
        documents: ReindexDocumentService,
        worker_id: str | None = None,
        concurrency: int = 2,
        max_retries: int = 3,
        poll_interval_seconds: float = 2.0,
        claim_stale_after: timedelta = timedelta(minutes=2),
        claim_renew_interval_seconds: float = 15.0,
        heartbeat_stale_after: timedelta = timedelta(seconds=45),
    ) -> None:
        if (
            concurrency < 1
            or max_retries < 1
            or poll_interval_seconds <= 0
            or claim_renew_interval_seconds <= 0
            or claim_renew_interval_seconds >= claim_stale_after.total_seconds()
        ):
            raise ValueError("Reindex worker limits must be positive.")
        self._repository = repository
        self._documents = documents
        self._worker_id = worker_id or uuid4().hex
        self._concurrency = concurrency
        self._max_retries = max_retries
        self._poll_interval_seconds = poll_interval_seconds
        self._claim_stale_after = claim_stale_after
        self._claim_renew_interval_seconds = claim_renew_interval_seconds
        self._heartbeat_stale_after = heartbeat_stale_after
        self._stop = asyncio.Event()
        self._run_lock = asyncio.Lock()
        self._task: asyncio.Task[None] | None = None

    async def create_job(self, document_ids: Sequence[str] | None = None) -> ReindexJobSnapshot:
        if document_ids is None:
            summaries = await self._documents.list_async()
            selected = [str(getattr(summary, "document_id")) for summary in summaries]
        else:
            selected = list(document_ids)
        return await self._repository.create_reindex_job(selected, requested_by="admin")

    async def reconcile_policy(self, policy_version: str) -> ReindexJobSnapshot | None:
        """Queue indexed documents whose active generation uses an older policy."""
        if not policy_version.strip():
            raise ValueError("Chunking policy version must not be blank.")
        records = await self._repository.list_documents()
        selected = [
            record.document_id
            for record in records
            if record.status == "indexed"
            and record.chunking_policy_version != policy_version
        ]
        if not selected:
            return None
        return await self._repository.create_reindex_job_if_absent(
            selected,
            requested_by=f"policy:{policy_version}",
        )

    async def status(self, job_id: str) -> ReindexJobSnapshot | None:
        return await self._repository.get_reindex_job(job_id)

    async def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._stop.clear()
        await self._repository.heartbeat_worker(
            worker_id=self._worker_id,
            worker_kind=self.worker_kind,
            status="STARTING",
        )
        self._task = asyncio.create_task(self._loop())

    async def aclose(self) -> None:
        self._stop.set()
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
        try:
            await self._repository.heartbeat_worker(
                worker_id=self._worker_id,
                worker_kind=self.worker_kind,
                status="STOPPED",
            )
        except GraphMetadataStoreError:
            _logger.warning("reindex worker stop heartbeat failed")

    async def run_once(self) -> int:
        async with self._run_lock:
            await self._repository.heartbeat_worker(
                worker_id=self._worker_id,
                worker_kind=self.worker_kind,
                status="RUNNING",
            )
            try:
                claims = await self._repository.claim_reindex_items(
                    worker_id=self._worker_id,
                    limit=self._concurrency,
                    max_retries=self._max_retries,
                    stale_after=self._claim_stale_after,
                )
                await asyncio.gather(*(self._process(claim) for claim in claims))
            except asyncio.CancelledError:
                raise
            except Exception:
                await self._record_failed_heartbeat("worker_cycle_failed")
                raise
            await self._repository.heartbeat_worker(
                worker_id=self._worker_id,
                worker_kind=self.worker_kind,
                status="IDLE",
                successful=True,
            )
            return len(claims)

    async def check_health(self) -> None:
        from backend.health import HealthProbeError

        worker = await self._repository.get_worker_status(self.worker_kind)
        if worker is None:
            raise HealthProbeError("worker_not_started", "Reindex worker has not started.")
        heartbeat = worker.last_heartbeat_at
        if datetime.now(timezone.utc) - heartbeat > self._heartbeat_stale_after:
            raise HealthProbeError("worker_heartbeat_stale", "Reindex worker heartbeat is stale.")
        if worker.status in {"FAILED", "STOPPED"}:
            raise HealthProbeError(
                worker.error_code or "worker_unavailable", "Reindex worker is unavailable."
            )

    async def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception as error:
                _logger.warning("reindex worker cycle failed: cause=%s", type(error).__name__)
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self._poll_interval_seconds)
            except TimeoutError:
                pass

    async def _process(self, claim: ReindexItemClaim) -> None:
        current_claim = claim
        index_task = asyncio.create_task(self._documents.index_document_async(claim.document_id))
        try:
            while True:
                done, _ = await asyncio.wait(
                    (index_task,), timeout=self._claim_renew_interval_seconds
                )
                if done:
                    await index_task
                    break
                current_claim = await self._repository.renew_reindex_item_claim(current_claim)
                await self._repository.heartbeat_worker(
                    worker_id=self._worker_id,
                    worker_kind=self.worker_kind,
                    status="RUNNING",
                )
        except asyncio.CancelledError:
            index_task.cancel()
            await asyncio.gather(index_task, return_exceptions=True)
            raise
        except StaleFencingTokenError:
            index_task.cancel()
            await asyncio.gather(index_task, return_exceptions=True)
            _logger.warning("stale reindex execution cancelled: job=%s", claim.job_id)
            return
        except Exception as error:
            if not index_task.done():
                index_task.cancel()
                await asyncio.gather(index_task, return_exceptions=True)
            error_code = self._safe_error_code(error)
            try:
                await self._repository.mark_reindex_item_failed(
                    current_claim,
                    error_code=error_code,
                    max_retries=self._max_retries,
                )
            except StaleFencingTokenError:
                _logger.warning("stale reindex failure ignored: job=%s", claim.job_id)
            return
        try:
            await self._repository.mark_reindex_item_succeeded(
                current_claim, max_retries=self._max_retries
            )
        except StaleFencingTokenError:
            _logger.warning("stale reindex success ignored: job=%s", claim.job_id)

    async def _record_failed_heartbeat(self, error_code: str) -> None:
        try:
            await self._repository.heartbeat_worker(
                worker_id=self._worker_id,
                worker_kind=self.worker_kind,
                status="FAILED",
                error_code=error_code,
            )
        except GraphMetadataStoreError:
            _logger.warning("reindex worker failure heartbeat failed")

    @staticmethod
    def _safe_error_code(error: Exception) -> str:
        if isinstance(error, DocumentNotFoundError):
            return "document_not_found"
        if isinstance(error, (DocumentBusyError, DocumentLeaseConflictError)):
            return "document_busy"
        if isinstance(
            error,
            (
                EmbeddingError,
                GraphIndexingError,
                GraphMetadataStoreError,
                MetadataStoreError,
                AsyncVectorStoreError,
            ),
        ):
            return "indexing_unavailable"
        return "reindex_failed"
