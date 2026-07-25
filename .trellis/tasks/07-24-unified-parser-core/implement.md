# 统一解析核心与 Markdown 兼容迁移实施清单

## Preconditions

- 用户已审核并批准 `prd.md` 与 `design.md`。
- 只有在用户明确批准启动后才运行 `task.py start`。
- Phase 2 开始前加载 `trellis-before-dev`，重新读取 backend、database、LlamaIndex、Markdown ingestion、embedding storage、graph retrieval、error handling 和 quality specs。
- 采用 inline 模式，不配置或派发 implement/check 子代理。

## Ordered Implementation

### 1. Characterization Baseline

[x] 建立非敏感 Markdown 黄金语料，覆盖标题、围栏代码、HTML、表格、列表、清洗、空内容、Unicode、offset、token overlap 和 YAML front matter。
[x] 在改生产类型前固定旧链路的完整 Chunk 与 TextNode 投影，并断言 `ParsedDocument.title` 取首个 H1、无则 None。
[x] 捕获迁移前单文档摄取墙钟与检索 P95 基线，作为性能不退化对照基准。
[x] 增加失败测试，描述 Registry、`0..N` 文档、单次 prepare 和双文档原子发布的目标行为。

Primary tests:

- `tests/backend/parsers/`
- `tests/backend/chunkers/test_document_chunker.py`
- `tests/backend/workflows/test_source_ingestion.py`
- existing Markdown cleaner/chunker/node tests

### 2. Domain Models and Parser Registry

- [x] Add framework-neutral source, provenance, table, parsed-document, Chunk and prepared-snapshot values under `src/backend/core/`.
- [x] Add Parser Protocol and deterministic Registry under `src/backend/parsers/`.
- [x] Add typed validation/Registry/Parser errors and safe error codes.
- [x] Unit-test invariants, selector normalization, conflicts, no-match, ordering, zero output and duplicate identities.

Rollback point: no workflow consumes new contracts yet; deleting only the newly added modules/tests returns to baseline.

### 3. Source Loader and Markdown Parser

- [x] Split safe source reading from Markdown decoding: the loader returns exact bounded bytes and stable source identity.
- [x] Implement `MarkdownParser` using the existing scanner and cleaner semantics.
- [x] Produce typed TextBlocks and conservative table structure with explicit text-only fallback; 可靠解析采用严格 GFM 判定（首行+分隔行+单元格数一致+无转义管道符），不满足降级 text_only 且文本不丢失。
- [x] `ParsedDocument.title` 取文档顺序首个 H1 文本，无 H1 则 None；front matter 不特殊解析。
- [x] Preserve current unsafe-name, missing-file, invalid UTF-8 and size error mappings.
- [x] Run golden block/provenance comparisons before changing the chunker boundary.

Likely files:

- `src/backend/loaders/markdown_source.py`
- new `src/backend/loaders/source_file.py`
- `src/backend/parsers/markdown_blocks.py`
- new `src/backend/parsers/markdown_parser.py`
- `src/backend/preprocess/markdown_cleaner.py`

### 4. Shared Chunker and Node Adapter

- [x] Refactor the existing Markdown chunker to consume `ParsedDocument/TextBlock` and emit shared `Chunk` without semantic changes.
- [x] Keep temporary compatibility helpers only for staged test migration.
- [x] Generalize `markdown_chunk_to_text_node` to the shared Chunk plus publication context.
- [x] Deterministically serialize heading paths/source spans and reject unsafe metadata.
- [x] Prove exact Chunk text/order/ID/token/heading/offset parity across the golden corpus.

Likely files:

- `src/backend/chunkers/markdown_chunker.py`
- new `src/backend/chunkers/document_chunker.py`
- `src/backend/core/contracts.py`
- `src/backend/workflows/llamaindex_nodes.py`

Rollback point: old workflow entry points remain wired until parity passes.

### 5. Single Prepare Workflow

- [x] Add `IngestionService.prepare(SourceFile) -> PreparedSourceSnapshot`.
- [x] Validate complete Parser output before Publisher mutation (`PreparedSourceSnapshot.__post_init__` enforces unique document IDs, unique logical keys, source ownership, contiguous chunk indexes; `IngestionService.prepare` constructs it once per source).
- [x] Route document detail through the shared prepare result. *(detail path landed: document_library.detail/detail_async delegate to IngestionService.prepare(file_name) when ingestion_service is wired, else legacy fallback; legacy_projection.to_markdown_chunk(Chunk) -> MarkdownChunk projects the 11 shared fields verbatim; 	est_document_library_prepare.py spies prove load/resolve/chunk each run exactly once and the legacy chunker is NOT called. Direct/graph publisher rewiring is item 4 below, still deferred.)*
- [x] Change direct and graph Publisher ports to accept the prepared snapshot or its prepared documents. *(direct publisher landed previously: `document_indexing.index_prepared_source(*, snapshot, identity, repository, vector_store, index) -> tuple[IndexDocumentResult, ...]` projects each `PreparedDocument` via `to_markdown_document`/`to_markdown_chunk` and delegates to the legacy `index_document` helper; `test_document_indexing_prepare.py` spies prove one prepare, exact projected chunks at the vector write path, no reload/reparse/rechunk. Graph publisher landed this session: `graph_indexing.index_prepared_source(*, snapshot, repository, chunk_store, entity_store, relation_store, embedding, extractor, summarize, owner_id, ...) -> tuple[GraphIndexingResult, ...]` projects each `PreparedDocument` via the same legacy projection and delegates to the legacy `index_graph_document` helper, passing `snapshot.chunking_policy_identity` as the `chunking_policy_version` so the SQL generation boundary matches the snapshot identity; `test_graph_indexing_prepare.py` combines the recording-service pattern (load/resolve/chunk each run exactly once) with the graph fake-repository/stores/embedding/extractor pattern to prove the projected chunks reach the extraction, embedding and chunk-vector write paths with the snapshot's document identity, source path, content hash and policy identity, plus an empty-snapshot case proving zero extraction/embedding/vector writes. Production composition wiring of `IngestionService` into `build_chat_dependencies`/`build_graph_dependencies` is deferred: both prepared publishers now exist but production still calls the legacy `index_document`/`index_graph_document` paths until a dedicated composition-wiring session swaps the call sites.)*
- [x] Use spies to prove no Publisher reloads, reparses or rechunks (`test_source_ingestion.py` spies assert load/resolve/parse/chunk each run exactly once per `prepare`; Publisher-side spy proof is part of the deferred Workflow-and-Publication test set once items 3-4 land).

Likely files:

- new `src/backend/workflows/source_ingestion.py`
- `src/backend/workflows/document_library.py`
- `src/backend/workflows/document_indexing.py`
- `src/backend/workflows/graph_indexing.py`
- `src/backend/composition.py`

### 6. Source-Level Persistence

> Progress split into **3a** (done: committed `f0c61e4` models + ports/tests), **3b** (done: committed `4a1dc60` nullable migration + design contracts), and **3c** (done 2026-07-25: staging + full atomic publish + active-pointer validation). Section 8 retrieval reads `source_generation_id` is the next round boundary per Q8.

- [x] Add an Alembic revision after `20260721_markdown_chunk_metadata` for sources, source generations/leases and source-generation ownership of logical documents/chunks. *(3a: migration `20260724_unified_parser_sources` — `sources`/`source_generations`/`source_leases` + nullable `source_generation_id` on `chunks`/`entities`/`relations`/`vector_pointers`.)*
- [x] Keep the migration additive; do not drop legacy structures. *(3a: `document_generations`/`document_leases` retained; upgrade/downgrade/re-upgrade verified on temp SQLite.)*
- [x] Add repository ports for source state, fenced lease, generation staging, transition, atomic publish, failure recovery and active-pointer validation. *(3a done: `acquire_source_lease`/`release_source_lease`/`current_source_state`/`begin_source_generation`/`transition_source_generation`/`publish_source_generation`/`mark_source_generation_failed`/`recover_abandoned_source_generations` + SQL round-trip tests. **3b done:** nullable migration + design contracts (commit `4a1dc60`). **3c done:** `stage_source_chunks`, full atomic `publish_source_generation` (pointer/aggregate/tombstone switching via `_publish_source_pointer` + reused `_activate_aggregate_revision`/`_tombstone_logical_record`), `validate_source_pointers` read-only drift probe, parallel `uq_chunk_source_generation` + `ix_chunk_source_active_lookup` (migration `20260725_chunk_source_constraints`), +11 persistence/migration tests. Section 8 retrieval hard-dependency deferred per Q8.)*
- [ ] Change internal reindex ownership from document to source while preserving current Markdown API projections. *(Deferred to §9 — reindex cutover is where document→source ownership actually lands.)*
- [x] Test upgrade from the previous head and SQL round trips for Parser/provenance/table state. *(3a: 4 new `tests/backend/persistence/test_source_repository.py` — lease lifecycle+conflict, generation publish round-trip, failure+recovery, workspace isolation; persistence 17 passed, backend 322 passed.)*

High-risk files:

- `src/backend/persistence/models.py`
- `src/backend/persistence/repository.py`
- `src/backend/persistence/graph_repository.py`
- `migrations/versions/20260724_unified_parser_sources.py`
- `src/backend/workflows/reindex_runtime.py`

Rollback point: previous tables and collections remain intact; failed new generations never become active.
#### 6.1 Slice 3b — nullable migration + contracts (this commit)

- [x] New Alembic revision `20260725_chunk_generation_nullable` after
  `20260724_unified_parser_sources` making `chunks.generation_id` nullable
  (FK retained, NULL allowed). Additive only; no parallel UQ/index added.
- [x] Record Q2–Q8 decisions in `design.md` "Slice 3b Contracts" before
  any staging/publish code lands.

#### 6.2 Slice 3c — staging + atomic publish (done 2026-07-25)

Contracts fixed by grill-me (see `design.md` "Slice 3b Contracts"). All
items except the §8 retrieval hard-dependency landed in this round; §8 is
the next round boundary per Q8.

- [x] `stage_source_chunks` — writes source-owned `ChunkRecord` rows
  with `source_generation_id` set, `generation_id = NULL`; deletes stale
  rows by `(workspace_id, source_generation_id)`. `chunk_pk` =
  `stable_hash(workspace\0source_generation_id\0chunk_id)`,
  `document_id` slot = `source_id` (Q3, Q5).
- [x] `_publish_source_pointer` — new helper, same shape as
  `_publish_pointer` but writing `VectorPointer.source_generation_id`
  and clearing `generation_id`; legacy `_publish_pointer` symmetrically clears
  `source_generation_id` (Q4). `_activate_aggregate_revision` and
  `_tombstone_logical_record` reused verbatim.
- [x] Full `publish_source_generation(*, grant, generation, pointers,
  tombstones=(), gc_retention=timedelta(hours=24))` — pointer/aggregate/
  tombstone switching + source-state commit in one fenced transaction (Q6).
  `pointers` is required; empty/tombstone snapshots pass `()` explicitly.
  Publication verifies staged Chunk/pointer coverage and removed-pointer
  tombstones before changing any active state, and rejects any tombstone that
  is not owned by the current active generation of that source.
- [x] Parallel UQ `uq_chunk_source_generation (workspace_id,
  source_generation_id, chunk_id)` and index `ix_chunk_source_active_lookup
  (workspace_id, document_id, source_generation_id)` — new Alembic revision
  `20260725_chunk_source_constraints` after `20260725_chunk_generation_nullable`
  (Q2, deferred-from-3b constraint now landed). `ix_chunk_source_active_lookup`
  uses `document_id` as the source_id slot per Q5.
  Downgrade discards only source-owned Chunk rows before the prior migration
  restores `generation_id NOT NULL`; legacy document-owned rows are retained.
- [x] `validate_source_pointers(*, source_id, sample_limit=50)
  -> SourcePointerAudit` — read-only drift probe; reads
  `sources.active_source_generation_id`, scans `vector_pointers` for rows in
  the source domain whose `source_generation_id != active`, returns a full
  count + separately bounded deterministic sample. Not wired into
  `current_source_state` (Q7).
- [ ] §8 retrieval reads `source_generation_id` — hard dependency triggered
  by source-owned pointer rows entering `vector_pointers` (Q8). **Deferred to
  the next round** per the Q8 boundary: slice 3c only writes source-owned
  pointers and validates drift; retrieval still reads the document-generation
  domain. §8 is the next large slice.
- [x] Validation: round-trip test for source-owned chunk staging + publish;
  ruff/mypy/pytest; alembic upgrade/downgrade reversible. 11 new tests in
  `tests/backend/persistence/test_source_repository.py`: stage+publish with
  pointer, wrong-source rejection, PREPARING-state requirement, idempotent
  re-stage, missing-pointer rejection, document/source pointer-domain transfer,
  drift count beyond the sample limit, unknown source, tombstone coverage,
  cross-source tombstone rejection, and data-bearing downgrade/re-upgrade.

### 7. Atomic Direct and Graph Publication

- [ ] Move source lease/generation coordination above individual logical documents.
- [ ] Stage every logical document and Chunk before vector publication.
- [ ] Remove direct-index delete-before-insert behavior.
- [ ] Tag direct TextNodes and graph VectorRecords with safe source-generation identity, flush and read back every required record.
- [ ] Publish all source pointers and version/cursor state in one fenced SQL transaction.
- [ ] Queue replaced vectors for rollback-protected GC only after commit.
- [ ] Extend restart-based crash tests to a two-document source and both Publisher paths.
- [ ] 增加并发测试：同一 `source_id` 并发上传串行化（后到者等待或失败、不交叉写替代际），不同 `source_id` 可并行。

High-risk files:

- `src/backend/workflows/document_indexing.py`
- `src/backend/workflows/graph_indexing.py`
- `src/backend/persistence/graph_repository.py`
- `src/backend/vector_store/chroma_store.py`
- `src/backend/vector_store/async_chroma.py`
- `tests/backend/recovery/test_generation_crash_matrix.py`

### 8. Active Visibility and Retrieval

- [ ] Validate direct and graph candidates against the active source generation/pointers.
- [ ] Oversample deterministically when stale physical records consume a candidate window.
- [ ] Preserve current retrieval DTOs, source paths, scores and Markdown API behavior.
- [ ] Test uncommitted and stale vectors, removed logical documents, workspace isolation and direct collection failure.

Likely files:

- `src/backend/retrievers/mixed_retriever.py`
- `src/backend/retrievers/graph_retrieval.py`
- new `src/backend/retrievers/active_vector_retriever.py`
- `src/backend/workflows/rag_answer.py`
- `src/backend/persistence/graph_repository.py`

### 9. Reindex Migration and Cutover

- [ ] Add independent ingestion/node/vector schema identities without changing Markdown rule versions.
- [ ] Queue/reuse `migration:unified-parser-v1` for every Markdown source.
- [ ] Resume stale claims and partial jobs using existing worker fencing.
- [ ] Add cutover validation for item completion, source/document/chunk counts, golden parity and absence of FAILED generations (four objective criteria).
- [ ] 暴露迁移期间 per-source 状态、进度计数和失败列表，供运维定位失败来源。
- [ ] Preserve old tables/collections and document the operational maintenance/cutover/rollback sequence.
- [ ] Keep existing admin reindex request/response and frontend schema unchanged.

### 10. Remove Production Markdown-Specific Boundaries

- [ ] Replace remaining production imports of `MarkdownDocument` and `MarkdownChunk` in document detail, direct indexing, graph indexing, persistence and composition.
- [ ] Remove compatibility helpers only after all migrated tests use shared contracts.
- [ ] Confirm the next local text-PDF Parser can register and reach both Publishers using only shared interfaces; use a fake Parser contract test, not a production PDF implementation.
- [ ] Update `.trellis/spec/backend/` contracts after implementation through `trellis-update-spec`.

## Validation Commands

Run targeted tests after each step, then the complete offline gate:

```powershell
uv run ruff check src tests
uv run mypy
uv run pytest
uv run alembic heads
$env:PYTHONPATH="src"
uv run python -m backend.evaluation run --fixture --dataset evals/datasets/rag-v1.jsonl
npm --prefix src/frontend run format:check
npm --prefix src/frontend run lint
npm --prefix src/frontend run typecheck
npm --prefix src/frontend run test -- --run
npm --prefix src/frontend run build
uv run python -m backend.evaluation perf --ingest-p95 20 --retrieval-p95 10 --baseline .trellis/tasks/07-24-unified-parser-core/perf-baseline.json
```

Migration tests must create a temporary SQLite database, upgrade it from `20260721_markdown_chunk_metadata`, and never point Alembic at the developer database. Do not run live provider tests unless the user separately authorizes the documented double opt-in.

## Review Gates

- [ ] Domain contracts and Registry tests pass before workflow migration.
- [ ] Markdown golden parity passes before old production types are removed.
- [ ] Source-level crash matrix passes before the new read path can be enabled.
- [ ] Migration resume and rollback evidence passes before maintenance cutover is documented as ready.
- [ ] `trellis-check` completes after implementation and again after any cross-layer correction.
- [ ] No batch file/directory deletion command is used; legacy cleanup remains out of scope.



