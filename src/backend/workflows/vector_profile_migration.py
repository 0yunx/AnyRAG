"""Administrator-driven vector-profile rebuild, validation, and cutover."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Protocol

from backend.persistence.graph_repository import ReindexJobSnapshot
from backend.persistence.vector_profile_migration import (
    VectorProfileMigrationRepository,
    VectorProfileMigrationSnapshot,
)


class VectorProfileMigrationError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class ReindexMigrationPort(Protocol):
    async def create_job(
        self, document_ids: Sequence[str] | None = None
    ) -> ReindexJobSnapshot: ...

    async def status(self, job_id: str) -> ReindexJobSnapshot | None: ...

    async def cancel_job(self, job_id: str) -> ReindexJobSnapshot | None: ...


@dataclass(frozen=True)
class VectorProfileMigrationView:
    migration: VectorProfileMigrationSnapshot | None
    reindex_job: ReindexJobSnapshot | None = None

    @property
    def ready_to_commit(self) -> bool:
        return (
            self.migration is not None
            and self.migration.state == "READY"
            and self.migration.expected_counts == self.migration.actual_counts
            and self.reindex_job is not None
            and self.reindex_job.state == "COMPLETED"
            and all(item.state == "SUCCEEDED" for item in self.reindex_job.items)
        )

    @property
    def rollback_available(self) -> bool:
        return self.migration is not None and self.migration.state != "ROLLED_BACK"


class VectorProfileMigrationCoordinator:
    """Keep migration transitions explicit and backed by durable SQL state."""

    def __init__(
        self,
        *,
        repository: VectorProfileMigrationRepository,
        reindex: ReindexMigrationPort,
        from_profile: str,
        to_profile: str,
        count_vectors: Callable[[], Awaitable[tuple[int, int, int]]],
        cleanup_vectors: Callable[[], Awaitable[None]],
    ) -> None:
        if not from_profile.strip() or not to_profile.strip() or from_profile == to_profile:
            raise ValueError("Vector-profile identities must be distinct and non-blank.")
        self._repository = repository
        self._reindex = reindex
        self._from_profile = from_profile
        self._to_profile = to_profile
        self._count_vectors = count_vectors
        self._cleanup_vectors = cleanup_vectors

    async def status(self) -> VectorProfileMigrationView:
        migration = await self._repository.current()
        if migration is None:
            return VectorProfileMigrationView(None)
        job = (
            await self._reindex.status(migration.reindex_job_id)
            if migration.reindex_job_id is not None
            else None
        )
        if migration.state in {"REBUILDING", "VALIDATING"}:
            if job is None:
                migration = await self._repository.set_state(
                    migration.migration_id,
                    "FAILED",
                    failure_code="reindex_job_missing",
                )
            elif job.state == "PARTIAL_FAILED":
                migration = await self._repository.set_state(
                    migration.migration_id,
                    "FAILED",
                    failure_code="reindex_failed",
                )
            elif job.state == "COMPLETED":
                counts = await self._count_vectors()
                migration = await self._repository.set_state(
                    migration.migration_id,
                    "VALIDATING",
                    actual_counts=counts,
                )
                if counts == migration.expected_counts:
                    migration = await self._repository.set_state(
                        migration.migration_id,
                        "READY",
                        actual_counts=counts,
                    )
        return VectorProfileMigrationView(migration, job)

    async def start(self, *, confirmed: bool) -> VectorProfileMigrationView:
        if not confirmed:
            raise VectorProfileMigrationError(
                "confirmation_required", "Explicit migration confirmation is required."
            )
        current = await self._repository.current()
        if current is not None and current.state != "ROLLED_BACK":
            raise VectorProfileMigrationError(
                "vector_profile_migration_conflict",
                "A vector-profile migration already exists for this workspace.",
            )
        migration = await self._repository.begin(
            from_profile=self._from_profile,
            to_profile=self._to_profile,
        )
        try:
            job = await self._reindex.create_job(None)
        except Exception:
            await self._repository.set_state(
                migration.migration_id,
                "FAILED",
                failure_code="reindex_start_failed",
            )
            raise
        migration = await self._repository.set_state(
            migration.migration_id,
            "REBUILDING",
            reindex_job_id=job.job_id,
        )
        return VectorProfileMigrationView(migration, job)

    async def commit(
        self,
        *,
        confirmed: bool,
        evaluation_acknowledged: bool,
    ) -> VectorProfileMigrationView:
        if not confirmed:
            raise VectorProfileMigrationError(
                "confirmation_required", "Explicit cutover confirmation is required."
            )
        if not evaluation_acknowledged:
            raise VectorProfileMigrationError(
                "evaluation_required", "Evaluation acknowledgement is required."
            )
        view = await self.status()
        migration = view.migration
        if migration is None:
            raise VectorProfileMigrationError(
                "vector_profile_migration_not_found", "No vector-profile migration exists."
            )
        if migration.to_profile != self._to_profile:
            raise VectorProfileMigrationError(
                "vector_profile_mismatch", "The migration target profile is not active."
            )
        if not view.ready_to_commit:
            raise VectorProfileMigrationError(
                "vector_profile_not_ready", "The vector-profile migration is not ready."
            )
        counts = await self._count_vectors()
        if counts != migration.expected_counts:
            await self._repository.set_state(
                migration.migration_id,
                "VALIDATING",
                actual_counts=counts,
            )
            raise VectorProfileMigrationError(
                "vector_count_mismatch", "Vector-profile counts do not match the baseline."
            )
        committed = await self._repository.commit(
            migration.migration_id,
            actual_counts=counts,
            evaluation_acknowledged=True,
        )
        return VectorProfileMigrationView(committed, view.reindex_job)

    async def rollback(self, *, confirmed: bool) -> VectorProfileMigrationView:
        if not confirmed:
            raise VectorProfileMigrationError(
                "confirmation_required", "Explicit rollback confirmation is required."
            )
        migration = await self._repository.current()
        if migration is None:
            raise VectorProfileMigrationError(
                "vector_profile_migration_not_found", "No vector-profile migration exists."
            )
        if migration.state == "ROLLED_BACK":
            raise VectorProfileMigrationError(
                "vector_profile_rollback_conflict", "The migration is already rolled back."
            )
        await self._repository.set_state(migration.migration_id, "ROLLING_BACK")
        if migration.reindex_job_id is not None:
            await self._reindex.cancel_job(migration.reindex_job_id)
        await self._cleanup_vectors()
        rolled_back = await self._repository.rollback(migration.migration_id)
        job = (
            await self._reindex.status(rolled_back.reindex_job_id)
            if rolled_back.reindex_job_id is not None
            else None
        )
        return VectorProfileMigrationView(rolled_back, job)
