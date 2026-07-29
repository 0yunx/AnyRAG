"""Explicit, resumable document reindex jobs driven by SQL state."""

import asyncio
import logging
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta, timezone
from typing import Protocol
from uuid import uuid4

from backend.embeddings.openai_compatible import EmbeddingError
from backend.loaders.markdown_source import DocumentNotFoundError
from backend.loaders.source_file import derive_document_id, derive_source_id
from backend.persistence.graph_repository import (
    AsyncGraphRepository,
    DocumentLeaseConflictError,
    GraphMetadataStoreError,
    ReindexItemClaim,
    ReindexJobSnapshot,
    StaleFencingTokenError,
    UnifiedCutoverStatus,
)
from backend.persistence.repository import DocumentBusyError, MetadataStoreError
from backend.vector_store.contracts import AsyncVectorStoreError
from backend.workflows.graph_indexing import GraphIndexingError

_logger = logging.getLogger(__name__)
_UNIFIED_MIGRATION_REQUESTER = "migration:unified-parser-v1"


class ReindexDocumentService(Protocol):
    async def list_async(self) -> Sequence[object]: ...

    async def index_document_async(self, document_id: str) -> object: ...

    async def source_id_for_document(self, document_id: str) -> str: ...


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
        self._cancelled_jobs: set[str] = set()
        self._active_index_tasks: dict[str, set[asyncio.Task[object]]] = {}

    async def create_job(self, document_ids: Sequence[str] | None = None) -> ReindexJobSnapshot:
        if document_ids is None:
            summaries = await self._documents.list_async()
            selected = [str(getattr(summary, "document_id")) for summary in summaries]
        else:
            selected = list(document_ids)
        source_ids = await self._resolve_source_ids(selected)
        return await self._repository.create_reindex_job(
            selected,
            requested_by="admin",
            source_ids=source_ids,
        )

    async def reconcile_unified_sources(
        self,
        policy_version: str,
        *,
        policy_identity_for: Callable[[str], str] | None = None,
        vector_schema_version: str = "source-vector-v1",
    ) -> ReindexJobSnapshot | None:
        """Queue every legacy or stale source for the unified cutover."""
        if not policy_version.strip() or not vector_schema_version.strip():
            raise ValueError("Unified reindex identities must not be blank.")
        legacy_records = await self._repository.list_documents()
        source_records = await self._repository.list_sources()
        sources_by_path = {record.relative_path: record for record in source_records}
        selected: dict[str, str] = {}
        for record in legacy_records:
            if record.status != "indexed":
                continue
            source = sources_by_path.get(record.source_path)
            if source is None or self._source_needs_reindex(
                source,
                policy_version=policy_version,
                policy_identity_for=policy_identity_for,
                vector_schema_version=vector_schema_version,
            ):
                selected[record.document_id] = derive_source_id(
                    workspace_id=self._repository.workspace_id,
                    relative_path=record.source_path,
                )
        for source in source_records:
            if source.status == "deleted" or not self._source_needs_reindex(
                source,
                policy_version=policy_version,
                policy_identity_for=policy_identity_for,
                vector_schema_version=vector_schema_version,
            ):
                continue
            selected.setdefault(
                derive_document_id(
                    workspace_id=self._repository.workspace_id,
                    file_name=source.relative_path,
                ),
                source.source_id,
            )
        if not selected:
            previous = await self._repository.latest_reindex_job(
                requested_by=_UNIFIED_MIGRATION_REQUESTER
            )
            if previous is not None:
                return previous
            if not legacy_records:
                return None
            return await self._repository.create_reindex_job_if_absent(
                (),
                requested_by=_UNIFIED_MIGRATION_REQUESTER,
                source_ids={},
            )
        return await self._repository.create_reindex_job_if_absent(
            tuple(selected),
            requested_by=_UNIFIED_MIGRATION_REQUESTER,
            source_ids=selected,
        )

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

    async def cancel_job(self, job_id: str) -> ReindexJobSnapshot | None:
        """Fence new claims and wait until any in-process publication has settled."""
        job = await self._repository.cancel_reindex_job(job_id)
        if job is not None and job.state == "CANCELLED":
            self._cancelled_jobs.add(job_id)
            tasks = tuple(self._active_index_tasks.get(job_id, ()))
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        async with self._run_lock:
            pass
        return job

    async def cutover_status(
        self, job_id: str, *, golden_parity_passed: bool
    ) -> UnifiedCutoverStatus | None:
        return await self._repository.unified_cutover_status(
            job_id=job_id,
            golden_parity_passed=golden_parity_passed,
        )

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
        try:
            if claim.source_id is not None:
                resolved_source_id = await self._documents.source_id_for_document(
                    claim.document_id
                )
                if resolved_source_id != claim.source_id:
                    await self._repository.mark_reindex_item_failed(
                        claim,
                        error_code="source_identity_mismatch",
                        max_retries=self._max_retries,
                    )
                    return
        except Exception as error:
            try:
                await self._repository.mark_reindex_item_failed(
                    claim,
                    error_code=self._safe_error_code(error),
                    max_retries=self._max_retries,
                )
            except StaleFencingTokenError:
                _logger.warning("stale reindex source resolution ignored: job=%s", claim.job_id)
            return
        if claim.job_id in self._cancelled_jobs:
            return
        index_task = asyncio.create_task(self._documents.index_document_async(claim.document_id))
        active_tasks = self._active_index_tasks.setdefault(claim.job_id, set())
        active_tasks.add(index_task)
        index_task.add_done_callback(active_tasks.discard)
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
            if claim.job_id in self._cancelled_jobs:
                return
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

    async def _resolve_source_ids(
        self, document_ids: Sequence[str]
    ) -> dict[str, str]:
        resolver = getattr(self._documents, "source_id_for_document", None)
        if resolver is None:
            return {}
        return {
            document_id: await resolver(document_id)
            for document_id in document_ids
        }

    @staticmethod
    def _source_needs_reindex(
        source: object,
        *,
        policy_version: str,
        policy_identity_for: Callable[[str], str] | None = None,
        vector_schema_version: str,
    ) -> bool:
        expected_policy = policy_version
        parser_id = getattr(source, "parser_id", None)
        if policy_identity_for is not None and isinstance(parser_id, str) and parser_id:
            expected_policy = policy_identity_for(parser_id)
            if not expected_policy.strip():
                raise ValueError("Chunk policy identity must not be blank.")
        collection_identity = getattr(source, "collection_identity", None)
        return (
            getattr(source, "status", None) != "indexed"
            or getattr(source, "chunking_policy_identity", None) != expected_policy
            or not isinstance(collection_identity, str)
            or vector_schema_version not in collection_identity
        )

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
