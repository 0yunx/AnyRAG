# Implementation plan

## 1. Stabilize ports and settings

- Replace concrete Chroma annotations/imports at workflow and dependency
  boundaries with project-owned protocols.
- Add typed vector-backend, Qdrant, and Redis cache settings; keep Chroma and
  disabled cache defaults.
- Add focused settings/composition tests.
- Verify: `uv run pytest tests/backend/test_composition.py` and
  `uv run mypy src/backend/composition.py src/backend/vector_store`.

## 2. Implement and verify Qdrant

- Add the Qdrant dependency and async adapter.
- Create/validate collection vector config, identity metadata, and keyword
  payload indexes.
- Implement every `AsyncVectorStore` operation and normalize errors.
- Add an in-memory/local-client test matrix for create, compatibility, batch
  upsert/update, filtering, lookup, deletion, and health.
- Verify: focused vector-store tests, Ruff, and mypy.

Rollback point: Chroma is still the default and can be tested independently.

## 3. Add migration/rebuild CLI

- Add a Chroma batch reader dedicated to migration rather than expanding the
  business port.
- Add dry-run identity validation, bounded pagination, stable upsert, counts,
  and actionable incompatible-index output.
- Document the compatible-copy path and authoritative old-index reindex path.
- Verify: migration unit tests with fake/in-memory stores and CLI exit codes.

## 4. Add parser-result Redis cache

- Define the parser-cache port and versioned JSON codec.
- Integrate it between parser resolution and chunking in `IngestionService`.
- Add disabled/no-op and Redis adapters with TTL, entry-size checks, and
  fail-open behavior.
- Verify: ingestion tests for hit/miss, key isolation, corrupt payloads,
  oversize values, and Redis failures.

Rollback point: disabled cache preserves the exact uncached path.

## 5. Add retrieval Redis cache and authoritative invalidation

- Persist a monotonic workspace index version in SQLite and advance it in the
  same transaction that publishes active source visibility.
- Define the retrieval-cache port, key builder, and versioned JSON codec.
- Wrap `MixedRetriever.retrieve` with cache lookup/store while preserving
  existing error/degradation behavior.
- Verify: migration/repository tests plus retrieval cache round-trip,
  workspace/model/parameter isolation, update/delete invalidation, corrupt
  payload, oversize value, and Redis failure cases.

Rollback point: disabling Redis bypasses the cache; the SQLite version column
or table remains harmless additive metadata.

## 6. Documentation and full quality gate

- Update `.env.example`, application configuration docs, README operations,
  and backend storage specs with backend selection, Qdrant compatibility,
  Redis TTL/size/maxmemory policy, migration, rebuild, and rollback commands.
- Run `uv lock` after dependency changes.
- Run `uv run ruff check .`, `uv run mypy src`, and `uv run pytest`.
- Review the complete source -> parse/cache -> chunk -> publish/version ->
  vector store -> retrieve/cache -> API flow.
- Confirm no MinIO dependency/configuration/code was introduced and no bulk
  file deletion command was used.
