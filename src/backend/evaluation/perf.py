"""Offline preparation-path performance baseline for the unified-parser migration.

Measures the pre-migration prep path (``scan_markdown_lines`` →
``clean_markdown`` → ``chunk_markdown``) over the checked-in golden Markdown
corpus, plus direct retrieval through ephemeral Chroma and migrated temporary
SQLite. The retrieval comparison runs the retained legacy document-pointer
query and the source-generation query in the same process, using identical
synthetic vectors and no provider access.

This is an *environment-relative* non-regression harness, not an absolute
ingest-time benchmark: it excludes embedding and vector writes. The comparison
verdict follows ``design.md`` — ingest P95 may not regress by more than 20% and
retrieval P95 by more than 10%. When the historical baseline has no retrieval
sample, the same-run legacy query is the environment-relative reference.
"""

from __future__ import annotations

import asyncio
import json
import os
import statistics
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from backend.chunkers.document_chunker import DocumentChunker
from backend.chunkers.markdown_chunker import TokenizedText, chunk_markdown
from backend.core.contracts import EMBEDDING_DIMENSION, MVP_EMBEDDING_MODEL
from backend.core.documents import SourceFile
from backend.core.graph import stable_hash
from backend.loaders.markdown_source import MarkdownDocument
from backend.loaders.source_file import derive_source_id
from backend.parsers.csv_parser import CsvParser
from backend.parsers.pdf_parser import PdfParser
from backend.persistence.graph_repository import AsyncGraphRepository
from backend.persistence.models import (
    ChunkRecord,
    DocumentGeneration,
    DocumentState,
    SourceGeneration,
    SourceState,
    VectorPointer,
)
from backend.preprocess.markdown_cleaner import clean_markdown
from backend.retrievers.graph_retrieval import search_active_vectors
from backend.vector_store.async_chroma import AsyncChromaVectorStore
from backend.vector_store.contracts import (
    VectorCollectionIdentity,
    VectorRecord,
    VectorSearchResult,
)

PERF_SCHEMA_VERSION = "anyrag-unified-parser-perf-v1"
DEFAULT_ITERATIONS = 20
DEFAULT_MAX_TOKENS = 40
DEFAULT_OVERLAP_TOKENS = 5
INGEST_REGRESSION_PCT = 20
RETRIEVAL_REGRESSION_PCT = 10
RETRIEVAL_RECORD_COUNT = 32
RETRIEVAL_TOP_K = 5


@dataclass(frozen=True)
class _OffsetTokenizer:
    model_id: str = "test/offset"
    fingerprint: str = "offset-v1"

    def encode(self, text: str) -> TokenizedText:
        return TokenizedText(
            tuple(range(len(text))),
            tuple((index, index + 1) for index in range(len(text))),
        )


def _golden_corpus() -> tuple[Path, tuple[tuple[str, str], ...]]:
    fixture_dir = (
        Path(__file__).resolve().parents[3]
        / "tests"
        / "backend"
        / "fixtures"
        / "markdown"
    )
    fixtures = tuple(
        (path.name, path.read_text(encoding="utf-8"))
        for path in sorted(fixture_dir.glob("*.md"))
    )
    return fixture_dir, fixtures


def _prep_once(file_name: str, text: str) -> None:
    document = MarkdownDocument(
        document_id=sha256(file_name.encode("utf-8")).hexdigest(),
        file_name=file_name,
        relative_path=file_name,
        content_hash=sha256(text.encode("utf-8")).hexdigest(),
        text=text,
    )
    clean_markdown(text)
    chunk_markdown(
        document=document,
        tokenizer=_OffsetTokenizer(),
        max_tokens=DEFAULT_MAX_TOKENS,
        overlap_tokens=DEFAULT_OVERLAP_TOKENS,
    )


def _format_prep_once(file_name: str, media_type: str, content: bytes) -> None:
    content_hash = sha256(content).hexdigest()
    source = SourceFile(
        workspace_id="default",
        source_id=derive_source_id(workspace_id="default", relative_path=file_name),
        file_name=file_name,
        relative_path=file_name,
        media_type=media_type,
        content=content,
        content_hash=content_hash,
        source_version=content_hash,
    )
    parser = PdfParser() if media_type == "application/pdf" else CsvParser()
    chunker = DocumentChunker(tokenizer=_OffsetTokenizer())
    for document in parser.parse(source):
        chunker.chunk(
            document,
            source_path=source.relative_path,
            source_version=source.source_version,
        )


def _measure_format_preparation(iterations: int) -> dict[str, float]:
    corpus_root = Path(__file__).resolve().parents[3] / "evals" / "corpus"
    fixtures = (
        ("pdf", "pdf-provenance.pdf", "application/pdf"),
        ("csv", "csv-provenance.csv", "text/csv"),
    )
    output: dict[str, float] = {}
    for format_name, file_name, media_type in fixtures:
        content = (corpus_root / file_name).read_bytes()
        samples: list[float] = []
        for _ in range(iterations):
            start = time.perf_counter()
            _format_prep_once(file_name, media_type, content)
            samples.append((time.perf_counter() - start) * 1000.0)
        output[format_name] = round(_percentile(samples, 95), 4)
    return output


async def _measure_retrieval_pair(
    *, database_url: str, iterations: int
) -> tuple[float, float]:
    """Measure legacy and source-owned direct retrieval against identical local data."""
    import chromadb
    from chromadb.config import Settings

    repository = AsyncGraphRepository(database_url)
    now = datetime.now(timezone.utc)
    legacy_document_id = "perf-legacy-document"
    legacy_generation_id = "perf-legacy-generation"
    source_id = "perf-source"
    source_generation_id = "perf-source-generation"
    legacy_chunk_ids = tuple(f"perf-legacy-chunk-{index}" for index in range(RETRIEVAL_RECORD_COUNT))
    source_chunk_ids = tuple(f"perf-source-chunk-{index}" for index in range(RETRIEVAL_RECORD_COUNT))
    legacy_physical_ids = tuple(f"perf-legacy-physical-{index}" for index in range(RETRIEVAL_RECORD_COUNT))
    source_physical_ids = tuple(f"perf-source-physical-{index}" for index in range(RETRIEVAL_RECORD_COUNT))
    try:
        await repository.ensure_workspace()
        async with repository._sessions.begin() as session:
            session.add(
                DocumentState(
                    document_id=legacy_document_id,
                    workspace_id=repository.workspace_id,
                    source_path="legacy.md",
                    active_generation_id=legacy_generation_id,
                    current_content_hash="legacy-hash",
                    chunking_policy_version="perf-policy",
                    collection_name="perf-legacy",
                    embedding_model=MVP_EMBEDDING_MODEL,
                    embedding_dimension=EMBEDDING_DIMENSION,
                    chunk_count=RETRIEVAL_RECORD_COUNT,
                    status="indexed",
                    last_error_code=None,
                    updated_at=now,
                )
            )
            session.add(
                DocumentGeneration(
                    generation_id=legacy_generation_id,
                    workspace_id=repository.workspace_id,
                    document_id=legacy_document_id,
                    state="COMMITTED",
                    fencing_token=1,
                    content_hash="legacy-hash",
                    chunking_policy_version="perf-policy",
                    collection_identity="perf-legacy",
                    attempt_id=None,
                    error_code=None,
                    created_at=now,
                    updated_at=now,
                    committed_at=now,
                    tombstone=False,
                    expected_chunk_count=RETRIEVAL_RECORD_COUNT,
                    expected_entity_count=0,
                    expected_relation_count=0,
                )
            )
            session.add(
                SourceState(
                    workspace_id=repository.workspace_id,
                    source_id=source_id,
                    relative_path="source.md",
                    file_name="source.md",
                    media_type="text/markdown",
                    active_source_generation_id=source_generation_id,
                    current_source_version="source-hash",
                    current_content_hash="source-hash",
                    parser_id="markdown",
                    parser_version="perf-parser",
                    chunking_policy_identity="perf-policy",
                    collection_identity="perf-source",
                    status="indexed",
                    last_error_code=None,
                    updated_at=now,
                )
            )
            session.add(
                SourceGeneration(
                    source_generation_id=source_generation_id,
                    workspace_id=repository.workspace_id,
                    source_id=source_id,
                    fencing_token=1,
                    state="COMMITTED",
                    parser_id="markdown",
                    parser_version="perf-parser",
                    chunking_policy_identity="perf-policy",
                    collection_identity="perf-source",
                    content_hash="source-hash",
                    source_version="source-hash",
                    expected_document_count=1,
                    expected_chunk_count=RETRIEVAL_RECORD_COUNT,
                    expected_entity_count=0,
                    expected_relation_count=0,
                    tombstone=False,
                    attempt_id=None,
                    error_code=None,
                    created_at=now,
                    updated_at=now,
                    committed_at=now,
                )
            )
            for index in range(RETRIEVAL_RECORD_COUNT):
                legacy_chunk_id = legacy_chunk_ids[index]
                source_chunk_id = source_chunk_ids[index]
                session.add(
                    ChunkRecord(
                        chunk_pk=stable_hash(f"legacy\0{index}"),
                        workspace_id=repository.workspace_id,
                        generation_id=legacy_generation_id,
                        document_id=legacy_document_id,
                        chunk_id=legacy_chunk_id,
                        chunk_index=index,
                        token_count=1,
                        heading_path="[]",
                        start_offset=index,
                        end_offset=index + 1,
                        text=f"legacy {index}",
                        source_path="legacy.md",
                        content_hash="legacy-hash",
                        source_generation_id=None,
                        created_at=now,
                    )
                )
                session.add(
                    ChunkRecord(
                        chunk_pk=stable_hash(f"source\0{index}"),
                        workspace_id=repository.workspace_id,
                        generation_id=None,
                        document_id=source_id,
                        chunk_id=source_chunk_id,
                        chunk_index=index,
                        token_count=1,
                        heading_path="[]",
                        start_offset=index,
                        end_offset=index + 1,
                        text=f"source {index}",
                        source_path="source.md",
                        content_hash="source-hash",
                        source_generation_id=source_generation_id,
                        logical_document_id="perf-source-document",
                        contributing_block_ids="[]",
                        source_spans="[]",
                        created_at=now,
                    )
                )
                session.add(
                    VectorPointer(
                        pointer_id=f"perf-legacy-pointer-{index}",
                        workspace_id=repository.workspace_id,
                        vector_kind="chunk",
                        logical_id=legacy_chunk_id,
                        physical_id=legacy_physical_ids[index],
                        aggregate_revision=index,
                        generation_id=legacy_generation_id,
                        source_generation_id=None,
                        updated_at=now,
                    )
                )
                session.add(
                    VectorPointer(
                        pointer_id=f"perf-source-pointer-{index}",
                        workspace_id=repository.workspace_id,
                        vector_kind="chunk",
                        logical_id=source_chunk_id,
                        physical_id=source_physical_ids[index],
                        aggregate_revision=index,
                        generation_id=None,
                        source_generation_id=source_generation_id,
                        updated_at=now,
                    )
                )

        client = chromadb.EphemeralClient(
            settings=Settings(anonymized_telemetry=False)
        )
        legacy_identity = VectorCollectionIdentity("perf_legacy_chunks", "chunk")
        source_identity = VectorCollectionIdentity(
            "perf_source_chunks", "chunk", schema_version="source-vector-v1"
        )
        legacy_store = AsyncChromaVectorStore(
            client.get_or_create_collection(
                name=legacy_identity.physical_name,
                metadata=legacy_identity.metadata(),
            ),
            legacy_identity,
        )
        source_store = AsyncChromaVectorStore(
            client.get_or_create_collection(
                name=source_identity.physical_name,
                metadata=source_identity.metadata(),
            ),
            source_identity,
        )
        vector = (1.0, *([0.0] * (EMBEDDING_DIMENSION - 1)))
        await legacy_store.upsert(
            tuple(
                VectorRecord(
                    record_id=chunk_id,
                    physical_id=physical_id,
                    workspace_id=repository.workspace_id,
                    content=f"legacy {index}",
                    embedding=vector,
                )
                for index, (chunk_id, physical_id) in enumerate(
                    zip(legacy_chunk_ids, legacy_physical_ids, strict=True)
                )
            )
        )
        await source_store.upsert(
            tuple(
                VectorRecord(
                    record_id=chunk_id,
                    physical_id=physical_id,
                    workspace_id=repository.workspace_id,
                    content=f"source {index}",
                    embedding=vector,
                )
                for index, (chunk_id, physical_id) in enumerate(
                    zip(source_chunk_ids, source_physical_ids, strict=True)
                )
            )
        )

        async def legacy_retrieve() -> tuple[VectorSearchResult, ...]:
            return await search_active_vectors(
                store=legacy_store,
                repository=repository,
                kind="chunk",
                query_embedding=vector,
                workspace_id=repository.workspace_id,
                top_k=RETRIEVAL_TOP_K,
                initial_candidates=RETRIEVAL_TOP_K * 2,
                candidate_cap=RETRIEVAL_TOP_K * 2,
                pointer_domain="legacy",
            )

        async def source_retrieve() -> tuple[VectorSearchResult, ...]:
            return await search_active_vectors(
                store=source_store,
                repository=repository,
                kind="chunk",
                query_embedding=vector,
                workspace_id=repository.workspace_id,
                top_k=RETRIEVAL_TOP_K,
                initial_candidates=RETRIEVAL_TOP_K * 2,
                candidate_cap=RETRIEVAL_TOP_K * 2,
            )

        for _ in range(3):
            if len(await legacy_retrieve()) != RETRIEVAL_TOP_K:
                raise RuntimeError("Legacy retrieval performance fixture is incomplete.")
            if len(await source_retrieve()) != RETRIEVAL_TOP_K:
                raise RuntimeError("Source retrieval performance fixture is incomplete.")

        legacy_samples: list[float] = []
        source_samples: list[float] = []

        async def sample(call) -> float:
            start = time.perf_counter()
            result = await call()
            elapsed = (time.perf_counter() - start) * 1000.0
            if len(result) != RETRIEVAL_TOP_K:
                raise RuntimeError("Retrieval performance fixture lost active candidates.")
            return elapsed

        for iteration in range(iterations):
            if iteration % 2:
                source_samples.append(await sample(source_retrieve))
                legacy_samples.append(await sample(legacy_retrieve))
            else:
                legacy_samples.append(await sample(legacy_retrieve))
                source_samples.append(await sample(source_retrieve))
        return _percentile(legacy_samples, 95), _percentile(source_samples, 95)
    finally:
        await repository.close()


def _measure_retrieval(iterations: int) -> tuple[float, float]:
    project_root = Path(__file__).resolve().parents[3]
    descriptor, raw_path = tempfile.mkstemp(prefix="anyrag-perf-", suffix=".sqlite3")
    os.close(descriptor)
    database_path = Path(raw_path)
    database_url = f"sqlite:///{database_path.as_posix()}"
    config = Config()
    config.set_main_option("script_location", str(project_root / "migrations"))
    config.set_main_option("sqlalchemy.url", database_url)
    try:
        command.upgrade(config, "head")
        return asyncio.run(
            _measure_retrieval_pair(database_url=database_url, iterations=iterations)
        )
    finally:
        database_path.unlink(missing_ok=True)


def _percentile(samples: list[float], pct: float) -> float:
    if not samples:
        return 0.0
    ordered = sorted(samples)
    index = max(0, min(len(ordered) - 1, round(len(ordered) * pct / 100) - 1))
    return ordered[index]


def measure_preparation(iterations: int = DEFAULT_ITERATIONS) -> dict[str, Any]:
    """Measure offline preparation and active direct retrieval."""
    _fixture_dir, fixtures = _golden_corpus()
    per_document: dict[str, float] = {}
    all_samples: list[float] = []
    for file_name, text in fixtures:
        samples: list[float] = []
        for _ in range(iterations):
            start = time.perf_counter()
            _prep_once(file_name, text)
            samples.append((time.perf_counter() - start) * 1000.0)
        per_document[file_name] = round(_percentile(samples, 95), 4)
        all_samples.extend(samples)
    retrieval_reference_p95, retrieval_p95 = _measure_retrieval(iterations)
    format_ingest_p95 = _measure_format_preparation(iterations)
    return {
        "perf_schema_version": PERF_SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "mode": "offline-prep",
        "scope": (
            "ingest=scan -> clean -> chunk; retrieval=ephemeral Chroma -> "
            "SQLite active-pointer validation"
        ),
        "tokenizer": "offset-v1 (char-level, deterministic)",
        "corpus": (
            "markdown=tests/backend/fixtures/markdown/*.md; "
            "pdf/csv=evals/corpus/*-provenance.*"
        ),
        "iterations": iterations,
        "ingest_p50_ms": round(_percentile(all_samples, 50), 4),
        "ingest_p95_ms": round(_percentile(all_samples, 95), 4),
        "ingest_mean_ms": round(statistics.mean(all_samples), 4) if all_samples else 0.0,
        "per_document_p95_ms": per_document,
        "format_ingest_p95_ms": format_ingest_p95,
        "retrieval_reference_p95_ms": round(retrieval_reference_p95, 4),
        "retrieval_p95_ms": round(retrieval_p95, 4),
        "retrieval_note": (
            "Same-run offline Chroma + SQLite comparison: legacy document pointers "
            "versus source-generation pointers."
        ),
    }


def compare_perf(
    *,
    baseline: dict[str, Any],
    current: dict[str, Any],
    ingest_regression_pct: int = INGEST_REGRESSION_PCT,
    retrieval_regression_pct: int = RETRIEVAL_REGRESSION_PCT,
) -> dict[str, Any]:
    if baseline.get("perf_schema_version") != PERF_SCHEMA_VERSION:
        raise ValueError("Perf baseline schema does not match the current schema.")
    verdicts: dict[str, Any] = {}
    regressed = False

    def _check(name: str, threshold_pct: int) -> None:
        nonlocal regressed
        before = baseline.get(name)
        after = current.get(name)
        same_run_reference = False
        if name == "retrieval_p95_ms" and before is None:
            before = current.get("retrieval_reference_p95_ms")
            same_run_reference = before is not None
        if before is None or after is None:
            verdicts[name] = {
                "baseline": before,
                "current": after,
                "verdict": "skipped",
                "reason": "baseline or current value missing",
            }
            return
        relative = (after - before) / before * 100.0 if before else 0.0
        if relative > threshold_pct:
            verdict = "regressed"
            regressed = True
        elif relative < -threshold_pct:
            verdict = "improved"
        else:
            verdict = "unchanged"
        verdicts[name] = {
            "baseline": before,
            "current": after,
            "relative_pct": round(relative, 4),
            "threshold_pct": threshold_pct,
            "verdict": verdict,
        }
        if same_run_reference:
            verdicts[name]["reference"] = "same-run legacy document-pointer retrieval"

    _check("ingest_p95_ms", ingest_regression_pct)
    _check("retrieval_p95_ms", retrieval_regression_pct)
    return {"comparison": verdicts, "regressed": regressed}


def read_perf(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError("Perf baseline is unavailable or invalid.") from error
    if not isinstance(value, dict):
        raise ValueError("Perf baseline must be a JSON object.")
    return value


def write_perf(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

