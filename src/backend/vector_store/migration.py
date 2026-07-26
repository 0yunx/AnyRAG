"""Bounded, restart-safe Chroma to Qdrant vector migration CLI."""

from __future__ import annotations

import argparse
import asyncio
from dataclasses import dataclass
from typing import Any, Mapping, Sequence, cast

import chromadb
from qdrant_client import QdrantClient

from backend.composition import AppSettings, load_settings
from backend.vector_store.contracts import (
    AsyncVectorStoreError,
    MetadataValue,
    SourceMetadataPolicy,
    VectorCollectionCompatibilityError,
    VectorCollectionIdentity,
    VectorKind,
    VectorRecord,
    validate_vector,
)
from backend.vector_store.qdrant_store import (
    QdrantVectorStore,
    build_qdrant_store,
    validate_qdrant_collection,
)


@dataclass(frozen=True)
class MigrationReport:
    kind: VectorKind
    source_collection: str
    point_count: int
    dry_run: bool


def _identity(settings: AppSettings, kind: VectorKind) -> VectorCollectionIdentity:
    name = {
        "chunk": settings.graph.chunk_collection,
        "entity": settings.graph.entity_collection,
        "relation": settings.graph.relation_collection,
    }[kind]
    return VectorCollectionIdentity(name, kind, schema_version="source-vector-v1")


def _validate_chroma_source(collection: Any, identity: VectorCollectionIdentity) -> None:
    actual = collection.metadata or {}
    required = identity.metadata()
    if any(actual.get(key) != value for key, value in required.items()):
        raise VectorCollectionCompatibilityError(
            f"Chroma collection {identity.physical_name!r} is missing compatible identity "
            "metadata; run the authoritative source reindex flow instead."
        )


def _records_from_batch(
    raw: Mapping[str, object],
    *,
    identity: VectorCollectionIdentity,
) -> tuple[VectorRecord, ...]:
    ids = raw.get("ids")
    embeddings = raw.get("embeddings")
    documents = raw.get("documents")
    metadatas = raw.get("metadatas")
    if not isinstance(ids, list):
        raise VectorCollectionCompatibilityError("Chroma migration returned malformed IDs.")
    if embeddings is None or documents is None or metadatas is None:
        raise VectorCollectionCompatibilityError(
            "Chroma migration requires embeddings, documents, and metadata."
        )
    embedding_rows = list(cast(Sequence[object], embeddings))
    document_rows = list(cast(Sequence[object], documents))
    metadata_rows = list(cast(Sequence[object], metadatas))
    if not (len(ids) == len(embedding_rows) == len(document_rows) == len(metadata_rows)):
        raise VectorCollectionCompatibilityError("Chroma migration batch columns are misaligned.")

    records: list[VectorRecord] = []
    for physical_id, embedding, document, metadata in zip(
        ids,
        embedding_rows,
        document_rows,
        metadata_rows,
        strict=True,
    ):
        if not isinstance(physical_id, str) or not isinstance(document, str):
            raise VectorCollectionCompatibilityError(
                "Chroma migration found a malformed physical ID or document."
            )
        if not isinstance(metadata, Mapping):
            raise VectorCollectionCompatibilityError(
                "Chroma migration found malformed vector metadata."
            )
        logical_id = metadata.get("logical_id")
        workspace_id = metadata.get("workspace_id")
        if not isinstance(logical_id, str) or not isinstance(workspace_id, str):
            raise VectorCollectionCompatibilityError(
                "Chroma migration requires logical_id and workspace_id metadata; "
                "run the authoritative source reindex flow instead."
            )
        vector = [float(value) for value in cast(Sequence[float], embedding)]
        validate_vector(vector, expected_dimension=identity.embedding_dimension)
        domain_metadata: dict[str, MetadataValue] = {
            str(key): value
            for key, value in metadata.items()
            if isinstance(key, str) and isinstance(value, (str, int, float, bool))
        }
        records.append(
            VectorRecord(
                record_id=logical_id,
                physical_id=physical_id,
                workspace_id=workspace_id,
                content=document,
                embedding=vector,
                metadata=domain_metadata,
            )
        )
    return tuple(records)


async def migrate_chroma_collection(
    *,
    collection: Any,
    identity: VectorCollectionIdentity,
    target: QdrantVectorStore | None,
    batch_size: int,
    dry_run: bool,
) -> MigrationReport:
    if batch_size < 1:
        raise ValueError("Migration batch size must be positive.")
    _validate_chroma_source(collection, identity)
    offset = 0
    point_count = 0
    while True:
        raw = collection.get(
            limit=batch_size,
            offset=offset,
            include=["embeddings", "documents", "metadatas"],
        )
        records = _records_from_batch(raw, identity=identity)
        if not records:
            break
        if not dry_run:
            if target is None:
                raise ValueError("A Qdrant target is required outside dry-run mode.")
            await target.upsert(records)
        point_count += len(records)
        offset += len(records)
        if len(records) < batch_size:
            break
    return MigrationReport(
        kind=identity.kind,
        source_collection=identity.physical_name,
        point_count=point_count,
        dry_run=dry_run,
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--kind",
        choices=("all", "chunk", "entity", "relation"),
        default="all",
    )
    parser.add_argument("--batch-size", type=int, default=256)
    parser.add_argument("--dry-run", action="store_true")
    return parser


async def _run(args: argparse.Namespace) -> tuple[MigrationReport, ...]:
    if not 1 <= args.batch_size <= 10_000:
        raise ValueError("--batch-size must be between 1 and 10000.")
    settings = load_settings()
    if not settings.storage.qdrant_url:
        raise ValueError("QDRANT_URL is required for Chroma to Qdrant migration.")
    chroma_client = chromadb.PersistentClient(
        path=str(settings.storage.chroma_persist_directory)
    )
    qdrant_client = QdrantClient(
        url=settings.storage.qdrant_url,
        api_key=settings.storage.qdrant_api_key,
        timeout=settings.storage.qdrant_timeout_seconds,
        check_compatibility=True,
    )
    kinds: tuple[VectorKind, ...] = (
        ("chunk", "entity", "relation")
        if args.kind == "all"
        else (cast(VectorKind, args.kind),)
    )
    reports: list[MigrationReport] = []
    try:
        prepared: list[tuple[VectorCollectionIdentity, Any]] = []
        for kind in kinds:
            identity = _identity(settings, kind)
            try:
                collection = chroma_client.get_collection(identity.physical_name)
            except Exception as error:
                raise VectorCollectionCompatibilityError(
                    f"Compatible Chroma collection {identity.physical_name!r} was not found; "
                    "run the authoritative source reindex flow first."
                ) from error
            _validate_chroma_source(collection, identity)
            try:
                validate_qdrant_collection(qdrant_client, identity)
            except VectorCollectionCompatibilityError:
                raise
            except Exception as error:
                raise AsyncVectorStoreError(
                    "Qdrant target validation failed."
                ) from error
            prepared.append((identity, collection))

        targets: dict[VectorKind, QdrantVectorStore] = {}
        if not args.dry_run:
            for identity, _collection in prepared:
                targets[identity.kind] = build_qdrant_store(
                    identity=identity,
                    client=qdrant_client,
                    timeout_seconds=settings.storage.qdrant_timeout_seconds,
                    source_metadata_limit=settings.graph.source_metadata_limit,
                    source_metadata_policy=cast(
                        SourceMetadataPolicy, settings.graph.source_metadata_policy
                    ),
                )
        for identity, collection in prepared:
            reports.append(
                await migrate_chroma_collection(
                    collection=collection,
                    identity=identity,
                    target=targets.get(identity.kind),
                    batch_size=args.batch_size,
                    dry_run=args.dry_run,
                )
            )
    finally:
        qdrant_client.close()
    return tuple(reports)


def main() -> None:
    args = _parser().parse_args()
    try:
        reports = asyncio.run(_run(args))
    except (AsyncVectorStoreError, ValueError) as error:
        raise SystemExit(str(error)) from error
    for report in reports:
        action = "validated" if report.dry_run else "migrated"
        print(f"{report.kind}: {action} {report.point_count} point(s) from {report.source_collection}")


if __name__ == "__main__":
    main()
