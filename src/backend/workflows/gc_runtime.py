"""Leased, retryable garbage collection for derived physical vectors."""

import logging
from dataclasses import dataclass
from typing import Protocol

from backend.persistence.graph_repository import (
    AsyncGraphRepository,
    GcLeaseConflictError,
)
from backend.vector_store.contracts import AsyncVectorStore

_logger = logging.getLogger(__name__)


class GcStoreMap(Protocol):
    def __getitem__(self, kind: str) -> AsyncVectorStore: ...


@dataclass(frozen=True)
class GcRunResult:
    claimed: int
    deleted: int
    failed: int
    skipped: int
    leader: bool


class GraphGcRunner:
    def __init__(
        self,
        *,
        repository: AsyncGraphRepository,
        stores: GcStoreMap,
        owner_id: str,
        retention_versions: int = 2,
        batch_size: int = 25,
    ) -> None:
        if retention_versions < 2 or batch_size < 1:
            raise ValueError("GC retention and batch size are invalid.")
        self._repository = repository
        self._stores = stores
        self._owner_id = owner_id
        self._retention_versions = retention_versions
        self._batch_size = batch_size

    async def run_once(self) -> GcRunResult:
        try:
            grant = await self._repository.acquire_gc_lease(owner_id=self._owner_id)
        except GcLeaseConflictError:
            return GcRunResult(0, 0, 0, 0, False)
        try:
            claims = await self._repository.claim_gc_jobs(
                grant=grant,
                limit=self._batch_size,
                retention_versions=self._retention_versions,
            )
            deleted = failed = skipped = 0
            for claim in claims:
                try:
                    ready = await self._repository.gc_job_ready_for_delete(
                        grant=grant, job_id=claim.job_id
                    )
                    if not ready:
                        skipped += 1
                        continue
                    await self._stores[claim.vector_kind].delete_physical_ids(
                        [claim.physical_id]
                    )
                    await self._repository.mark_gc_job_succeeded(
                        grant=grant, job_id=claim.job_id
                    )
                    deleted += 1
                except Exception as error:
                    failed += 1
                    _logger.warning(
                        "gc job failed: workspace=%s kind=%s cause=%s",
                        claim.workspace_id,
                        claim.vector_kind,
                        type(error).__name__,
                    )
                    try:
                        await self._repository.mark_gc_job_failed(
                            grant=grant,
                            job_id=claim.job_id,
                            error_code=type(error).__name__,
                        )
                    except Exception:
                        _logger.warning(
                            "gc failure state could not be recorded: job=%s", claim.job_id
                        )
            return GcRunResult(len(claims), deleted, failed, skipped, True)
        finally:
            await self._repository.release_gc_lease(grant)


async def run_recovery_and_gc(
    *,
    repository: AsyncGraphRepository,
    stores: GcStoreMap,
    owner_id: str,
    retention_versions: int,
    batch_size: int = 25,
) -> GcRunResult:
    await repository.recover_abandoned_generations(limit=batch_size)
    return await GraphGcRunner(
        repository=repository,
        stores=stores,
        owner_id=owner_id,
        retention_versions=retention_versions,
        batch_size=batch_size,
    ).run_once()
