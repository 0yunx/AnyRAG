# BGE-M3 Qdrant hybrid sparse retrieval implementation plan

## Preconditions

- Task remains in `planning` until the user approves `prd.md`, `design.md`, and
  this plan.
- Before edits, load `trellis-before-dev` plus backend directory, error,
  embedding-storage, graph-retrieval, unified-ingestion, API, LlamaIndex, and
  quality specs.
- Preserve all existing user changes. Do not delete v1 Qdrant collections,
  existing model assets, or unrelated files.
- Use the current inline workflow; no implementation/check sub-agents or JSONL
  manifests are required.

## Phase A - Dependency and configuration boundary

- [x] Add a `local-embedding` optional dependency set with pinned compatible
      FlagEmbedding/Transformers/Torch requirements; refresh `uv.lock` without
      changing unrelated dependency ranges.
- [x] Add backend/profile, local model, device, FP16, batch, concurrency,
      learned-sparse, RRF, and v2 collection settings to `composition.py`.
- [x] Model valid combinations as explicit profiles. Reject local+v1,
      remote+v2, local+Chroma, blank/unsafe model paths, non-allowlisted repo or
      revision, CPU+FP16, `auto` device, and configured worker count other than
      one.
- [x] Update `.env.example` and configuration design docs with the local v2
      default and complete v1 rollback profile.
- [x] Extend composition tests before building heavyweight runtime objects.

Validation:

```powershell
uv lock --check
uv run pytest tests/backend/test_composition.py -q
```

Rollback point: settings and dependency metadata only; no storage mutation.

## Phase B - Reproducible model installer

- [x] Add an allowlisted local BGE-M3 installer/CLI using one immutable model
      revision. Resolve the destination below `.venv/models/bge-m3`.
- [x] Download to a unique staging directory, verify required tokenizer/config/
      safetensor files and recorded hashes, publish an immutable version, then
      atomically replace `current.json`.
- [x] Add cancellation/failure cleanup that removes only explicitly known staging
      files one at a time; never recursively delete directories.
- [x] Make a valid repeat installation a no-op and reject corrupt, partial,
      wrong-repository, wrong-revision, symlink/reparse-point, or path-escape
      publications.
- [x] Unit-test the downloader with local fixtures and no network.

Validation:

```powershell
uv run pytest tests/backend/embeddings/test_local_bge_m3_installer.py -q
```

Rollback point: no application wiring; remove no published model automatically.

## Phase C - Shared local embedding runtime

- [x] Add project-owned dense/sparse/hybrid embedding values, identity, validation,
      and async runtime protocol.
- [x] Implement `LocalBgeM3Runtime` with lazy FlagEmbedding import, local path
      loading, strict CUDA/explicit CPU handling, FP16 policy, ordered batching,
      `asyncio.to_thread`, and one inference semaphore.
- [x] Convert `lexical_weights` to sorted validated Qdrant-compatible sparse
      vectors without IDF modification.
- [x] Add a dense-only compatibility wrapper for existing LlamaIndex and graph
      callers.
- [x] Refactor FastAPI/composition ownership so one shared runtime is constructed
      above all workspace graphs and closed after them. Keep the remote adapter
      factory available only for the rollback profile.
- [x] Prove multiple workspaces receive the same fake runtime instance and no
      workspace payload enters shared state.
- [x] Add health/readiness and safe error mapping for missing assets, CUDA
      unavailable, model load failure, queue saturation, invalid output, and
      closed runtime.

Validation:

```powershell
uv run pytest tests/backend/embeddings tests/backend/test_composition.py tests/backend/api/test_auth_api.py -q
uv run mypy src/backend/embeddings src/backend/composition.py src/backend/api/app.py
```

Rollback point: remote profile remains testable; no collection schema change.

## Phase D - Qdrant v2 contracts and adapter

- [x] Extend collection identity with explicit v1/v2 vector profile, names,
      embedding revision, and sparse protocol metadata.
- [x] Add sparse validation and optional sparse data to vector records without
      breaking dense-only fakes/adapters.
- [x] Add `AsyncHybridVectorStore` sparse search/subset methods and reusable
      active-pointer refill coordination.
- [x] Extend Qdrant creation/validation for named `dense` and named `sparse`
      Chunk vectors and named `dense` Entity/Relation vectors. Require
      `modifier=None` for BGE-M3 sparse.
- [x] Upsert Chunk dense+sparse in one point. Query v2 dense/sparse with explicit
      `using` names and mandatory workspace filters.
- [x] Keep v1 validation, migration CLI, and Chroma behavior unchanged for their
      profiles. Reject sparse records in Chroma.
- [x] Test wrong names/config/metadata, malformed sparse values, workspace
      isolation, subset search, multiple physical versions, readback, delete,
      and mixed-profile rejection against Qdrant local client fixtures.

Validation:

```powershell
uv run pytest tests/backend/vector_store/test_qdrant_store.py tests/backend/vector_store/test_migration.py -q
uv run mypy src/backend/vector_store
```

Rollback point: v1 adapter still passes; v2 test collections are isolated.

## Phase E - Hybrid indexing and publication

- [x] Change graph indexing to request one aligned hybrid batch for all ordered
      Chunk/Entity/Relation texts; persist sparse only on Chunk records.
- [x] Preserve one physical point and one SQL manifest entry per logical record.
- [x] Include complete v2 model/vector identity in source generation identity and
      unchanged checks.
- [x] Read back and validate both named Chunk vectors before marking
      `VECTOR_WRITTEN` or publishing SQL pointers.
- [x] Route inference/Qdrant/cancellation failures through existing failed
      generation and immediate-GC behavior.
- [x] Test no-op identity, update, tombstone, partial write, invalid sparse
      output, readback mismatch, retry, fencing conflict, shared graph aggregate,
      and source-generation publication.

Validation:

```powershell
uv run pytest tests/backend/workflows/test_graph_indexing.py tests/backend/workflows/test_graph_indexing_prepare.py tests/backend/persistence -q
```

Rollback point: do not point a real environment at v2 until migration phases are
implemented and validated.

## Phase F - Direct hybrid retrieval and diagnostics

- [x] Encode route texts once and use direct dense+sparse plus existing
      entity/relation dense vectors.
- [x] Refill and SQL-validate dense and sparse ranked lists independently before
      fusion.
- [x] Implement deterministic weighted RRF with default `k=60`, equal weights,
      deduplication, and stable tie-break rules. Do not add raw scores.
- [x] Present the fused list as logical `direct`, then retain the existing
      direct/entity/relation round-robin and one final rerank.
- [x] Implement one-method fail-open and both-method fail-closed behavior with
      sanitized reasons. A model inference failure never invokes the rollback
      backend implicitly.
- [x] Extend core/API/frontend schemas with additive sparse recall, method ranks,
      RRF score, and existing rerank movement. Preserve old `vector_recall`.
- [x] Include complete profile/RRF identity in retrieval-cache keys; continue to
      skip degraded cache writes.
- [x] Test dense-only, sparse-only, overlap, ties, stale points, route loss,
      explicit entity/relation parity, cache isolation, rerank, and budget flow.

Validation:

```powershell
uv run pytest tests/backend/retrievers tests/backend/workflows/test_retrieve_rag.py tests/backend/cache/test_retrieval_cache.py tests/backend/api/test_app.py -q
```

Rollback point: `HYBRID_SPARSE_ENABLED=false` retains local dense-only v2 for
diagnosis; full v1 rollback uses the profile migration path.

## Phase G - Maintenance migration, cutover, and rollback

- [x] Add an Alembic revision for vector-profile migration jobs, normalized
      document/source/pointer baseline rows, maintenance state, counts, profile
      identities, failure code, and timestamps.
- [x] Add repository operations to enter maintenance transactionally, drain or
      reject active leases, capture an exact baseline, claim/retry v2 work,
      validate all gates, commit cutover, and restore the baseline.
- [x] Extend `ReindexCoordinator` with an explicit v2 requested-by/profile path;
      do not auto-create a v2 job at startup. Use concurrency one by default.
- [x] Gate RAG, Agent, upload, delete, and competing reindex operations while
      maintenance is active. Keep authorized status, cancel, recovery, and
      rollback available.
- [x] Add cutover checks for source/job completion, unresolved failures,
      manifests/pointers, per-kind counts, exact model/collection identity, and
      golden/evaluation acknowledgement.
- [x] On rollback, restore source/document active state and every vector pointer
      in one fenced SQL transaction, invalidate caches, queue v2 points for GC,
      and keep reads closed until restart under the remote+v1 profile.
- [x] Extend admin API DTOs/routes and Operations UI for maintenance state,
      progress, validation, explicit confirmation, cancellation, and rollback.
- [x] Test crash/restart at every state, stale fencing, active lease conflict,
      cancellation, repeated start/rollback, multi-workspace isolation, API
      authorization, maintenance routing, and exact baseline restoration.
- [x] Run Alembic head -> previous -> head against a temporary database and
      prove the previous schema remains usable by the v1 profile.

Validation:

```powershell
uv run pytest tests/backend/workflows/test_reindex_runtime.py tests/backend/api/test_app.py tests/backend/persistence -q
uv run alembic upgrade head
uv run alembic downgrade -1
uv run alembic upgrade head
```

Rollback point: keep v1 collections and rollback adapter intact; never delete
v1 assets in this task.

## Phase H - Evaluation and operator documentation

- [x] Add Precision@K and NDCG@K to the deterministic evaluator without changing
      existing metric meanings.
- [x] Record embedding/vector/RRF profile identity in reports.
- [x] Add fixture/real-run modes for dense, learned sparse, hybrid direct,
      current mix, new mix, and new mix plus rerank.
- [x] Add exact-term Chinese, paraphrase, multi-Chunk, and no-result cases; keep
      gold spans independent of regenerated Chunk IDs.
- [x] Update README, configuration, migration, rollback, model installation,
      Qdrant startup, single-worker, disk/VRAM, and troubleshooting docs.
- [x] Update frontend diagnostics and operations tests, accessibility checks,
      and responsive layout only where new fields/actions require it.

Validation:

```powershell
uv run pytest tests/backend/evaluation -q
Push-Location src/frontend
npm run format:check
npm run lint
npm run typecheck
npm test -- --run
npm run build
Pop-Location
```

## Phase I - Install assets and final quality gate

- [x] Run the dependency sync for `local-embedding` in the project `.venv`.
- [x] Run the pinned model installer to `.venv/models/bge-m3` and rerun it to
      prove idempotency. Record safe model identity, not local secrets.
- [x] Start local Qdrant 1.16+ if not already available; validate v1 collections
      without mutating them and create isolated v2 collections.
- [x] Run a bounded real local BGE-M3 smoke test on CUDA and verify one request
      returns 1024D dense plus non-empty finite sparse weights for Chinese text.
- [x] Run the full backend/frontend/static/migration test gate.
- [x] Enter maintenance explicitly, run a bounded migration rehearsal on fixture
      data, validate cutover, then rehearse baseline rollback. Do not migrate the
      user's full corpus until the user explicitly approves that external-state
      operation after reviewing the rehearsal.
- [x] Run the project retrieval performance gate and compare the six evaluation
      profiles. Do not declare success solely because the new code runs.

Validation:

```powershell
uv sync --extra local-embedding
uv run python -m backend.embeddings.local_bge_m3 install
uv run python -m backend.embeddings.local_bge_m3 install
uv run ruff check .
uv run mypy src
uv run pytest -q
```

Final rollback point: v1 collections and the remote adapter remain available;
v2 collection deletion and v1 retirement require a separate approved task.

## Review gates

1. Review settings/model identity before dependency sync or model download.
2. Review v2 collection metadata before any real collection creation.
3. Review migration schema and baseline restoration tests before real reindex.
4. Review fixture migration/evaluation results before touching the full corpus.
5. Run `trellis-check` after implementation and before commit/spec updates.
