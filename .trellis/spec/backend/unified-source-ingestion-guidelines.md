# Unified Source Ingestion Guidelines

## Scenario: Format-neutral preparation and atomic source publication

### 1. Scope / Trigger

Use this contract when adding a file/connector format, changing Parser or Chunk
provenance, publishing vectors, changing source-generation persistence, or
filtering retrieval candidates. Markdown is the compatibility baseline; a new
format adds source validation, a Parser, and only the block-to-Chunk policy it
actually needs. It must not copy document detail, graph/direct publication,
reindex, deletion, or active-visibility workflows.

### 2. Signatures

```python
class Parser(Protocol):
    parser_id: str
    parser_version: str
    supported_media_types: tuple[str, ...]
    supported_extensions: tuple[str, ...]
    def parse(self, source: SourceFile) -> tuple[ParsedDocument, ...]: ...

IngestionService.prepare(source_locator: str) -> PreparedSourceSnapshot

index_prepared_source(
    *, snapshot: PreparedSourceSnapshot, repository: AsyncGraphRepository,
    chunk_store: AsyncVectorStore, entity_store: AsyncVectorStore,
    relation_store: AsyncVectorStore, ...
) -> tuple[GraphIndexingResult, ...]

AsyncGraphRepository.stage_source_documents(*, generation, documents) -> None
AsyncGraphRepository.stage_source_chunks(*, generation, chunks) -> None
AsyncGraphRepository.stage_source_vector_manifest(*, generation, entries) -> None
AsyncGraphRepository.renew_source_lease(grant, *, ttl) -> SourceLeaseGrant
AsyncGraphRepository.graph_pointer_baseline(
    *, entity_ids, relation_ids
) -> tuple[GraphPointerBaseline, ...]
AsyncGraphRepository.publish_source_generation(
    *, grant, generation, pointers, tombstones=(), graph_baseline=()
) -> SourceGenerationSnapshot
```

The additive SQL ownership shape is `sources -> source_generations ->
source_documents -> source_blocks`, with source-owned `chunks` and
`source_generation_vectors`. A source-owned Chunk keeps `document_id=source_id`
for the ownership join and stores the true logical identity in
`logical_document_id`.

### 3. Contracts

- The only authoritative preparation chain is `SourceFile ->
  ParsedDocument[] -> TextBlock[] -> Chunk[] -> TextNode[]`.
- Core values are frozen, project-owned, and framework-neutral. Source locators
  are safe relative values. SourceSpan offsets are both present or both absent;
  Chunk offsets are non-negative and non-empty. A prepared snapshot verifies
  Parser identity, source ownership, source path/version, unique IDs, contiguous
  indexes, and contributing block IDs before a Publisher can mutate storage.
  A heading/blank-only document may produce zero Chunks; any document with a
  nonblank indexable block must produce at least one.
- Local Markdown loading reads at most `MAX_MARKDOWN_BYTES + 1` bytes. The extra
  byte detects overflow without loading an unbounded file placed directly in
  the maintenance document root; overflow raises the same `DocumentSizeError`
  used by upload validation.
- Registry resolution uses one normalized `(media_type, extension)` selector.
  Registration conflicts and no-match are typed failures; Parser failure never
  falls through to another implementation.
- Default-workspace Markdown preserves `sha256(file_name)`. Non-default
  workspaces use `sha256(workspace_id + "\0" + file_name)` consistently in the
  Parser, document library, and reindex reconciliation.
- Strict structured Markdown tables require matching header, delimiter, and
  data-row widths with no escaped-pipe/inline interference. Otherwise retain
  faithful text and persist `text_only` with no guessed cells.
- One `(workspace_id, source_id)` lease owns the complete publication. Stage
  logical documents/blocks and Chunks, persist every physical-vector manifest
  entry, then upsert/flush/read back vectors. Only one fenced SQL transaction
  switches pointers, source version/cursor, Parser/schema identity, and the
  generation to `COMMITTED`. Long-running publication renews the same fencing
  identity before its TTL; renewal failure is checked before transition and
  publish.
- `PREPARING`/`VECTOR_WRITTEN` failure or cancellation keeps the prior active
  source visible and queues every manifested physical vector for immediate,
  non-rollback-protected GC. Recovery treats a missing, expired, or different
  fencing-token lease as abandonment. Startup/admin/periodic recovery covers
  both retained document generations and source generations. Retention-window
  recalculation applies only to jobs still marked `rollback_protected=True`;
  it must never re-protect an explicitly unprotected failed or unpublished
  vector.
- Retrieval accepts a Chunk only when the current logical pointer and either
  the active document generation or active indexed source generation match.
  Keep legacy/source predicates as separately indexable SQL branches (for
  example `UNION ALL`); avoid a dual outer-join plus `OR` hot path.
- Entity/relation aggregation snapshots every affected graph pointer before it
  reads active evidence. Publication CAS-claims those baselines in sorted order;
  a conflict reopens the same fenced generation, reuses extraction evidence,
  rereads active evidence, and retries within a fixed budget.
- A reopened generation keeps its vector manifest append-only by
  `(vector_kind, logical_id)`, and a key cannot change physical identity.
  Publication requires every current pointer to be manifested, then atomically
  queues any manifested-but-unpublished retry vectors for immediate,
  non-rollback-protected GC. Do not replace the manifest between CAS attempts:
  an affected graph ID may disappear and later reappear with the same physical
  identity before the retry budget is exhausted.
- A physically isolated `source-vector-v1` collection validates candidates
  through the source-pointer SQL branch only. Compatibility collections may use
  both separately indexable legacy/source branches. Performance comparisons run
  both domains through the same refill coordinator and vary only collection and
  pointer ownership.
- A source publication must carry forward entity/relation pointers owned by its
  active generation even when its current chunks no longer contribute that
  graph ID. A graph pointer owned by another source may be tombstoned only when
  authoritative SQL proves no active evidence remains after excluding the
  publishing source. Chunk pointers are never tombstoned across source owners.
- Production composition builds the shared preparation service and source-owned
  Publisher only. Legacy synchronous types/tables/collections may remain for
  rollback, but they are not a second production parse/index path.
- An upgrade migration may run in the background, but RAG/Agent reads and the
  required readiness probe remain unavailable until the latest migration job,
  actual counts, unresolved-failure check, and
  `UNIFIED_GOLDEN_PARITY_PASSED=true` all pass. Fresh databases with no migration
  job do not require this operator acknowledgement.

### 4. Validation & Error Matrix

| Condition | Required result |
| --- | --- |
| duplicate/invalid Parser selector or no exact match | typed Registry error before parse |
| cross-source span, unknown block ID, unsafe path, mismatched source version | `PreparedSnapshotError` before Publisher mutation |
| nonblank indexable document produces zero Chunks | `PreparedSnapshotError` before Publisher mutation; heading/blank-only remains valid |
| local Markdown source exceeds `MAX_MARKDOWN_BYTES` | bounded read raises `DocumentSizeError`; do not parse or publish |
| invalid UTF-8 Markdown | preserve the safe document encoding error |
| same source has another live lease | `SourceLeaseConflictError`; document API returns 409 |
| lease missing/expired/replaced before transition or publish | stale fencing failure; old active generation remains visible |
| source work approaches lease TTL | CAS-renew the same fencing token; never reacquire and replace it |
| affected graph pointer changes after evidence was read | rollback publish, reopen generation, recompute from active evidence, bounded retry |
| a re-staged manifest key changes physical ID | reject staging; one generation/key has one deterministic physical identity |
| a committed retry manifest contains records absent from final pointers | enqueue those physical IDs for immediate non-rollback-protected GC in the publish transaction |
| GC retention is recalculated after an immediate source-vector job is queued | the job remains unprotected and is claimable as soon as it is eligible |
| vector count/readback or manifest/pointer set differs | publication fails; generation becomes recoverable `FAILED` |
| cancellation before commit | mark/shield failure recording, queue manifested vectors, propagate cancellation |
| lease release fails after commit | log safe cause type; do not change the committed success |
| stale physical Chroma record | SQL pointer validation rejects it and refill continues |
| graph tombstone still has other active evidence | reject cross-owner tombstone |
| migration job/count/golden/unresolved-failure gate is incomplete | readiness and RAG/Agent routes return safe 503; maintenance APIs remain available |
| performance comparison exceeds ingest 20% or retrieval 10% | `backend.evaluation perf` returns non-zero |

### 5. Good / Base / Bad Cases

- Good: one source emits two logical documents; both documents, blocks, Chunks,
  direct vectors, graph aggregates, pointers, and source version become visible
  in one commit.
- Base: empty Markdown emits one logical document and zero Chunks; a Parser may
  also emit zero logical documents to atomically remove the prior source.
- Base: heading/blank-only Markdown emits one logical document and zero Chunks;
  prose, code, list, quote, table, or HTML content cannot silently do so.
- Good: source A and B share an entity. A removes its evidence twice; A carries
  the aggregate pointer backed by B. When B is the final contributor and is
  deleted, SQL proves no evidence remains and tombstones the graph pointer.
- Good: two different sources concurrently add the same entity; one publisher
  detects the changed baseline and recomputes an aggregate containing both.
- Good: a retry drops a graph ID written by an earlier attempt; the old physical
  ID remains manifested until commit and then enters GC. If the ID reappears on
  a later attempt, the final pointer keeps it and no GC job is created for it.
- Base: a failed source attempt is retained for audit but a later committed
  generation for that source resolves it for cutover readiness.
- Bad: publish each logical document independently, delete old vectors before
  the source commit, read an unbounded maintenance file, trust Chroma metadata
  as active state, silently try a second Parser, allow a source to tombstone
  another source's Chunk pointer,
  replace the vector manifest on every CAS attempt, run a guaranteed-empty
  legacy SQL branch for an isolated source collection, compare asymmetric
  retrieval coordinators, re-protect an explicitly unprotected GC job, serve a
  partially migrated collection, or reacquire instead of renewing a
  long-running source lease.

### 6. Tests Required

- Domain/Registry tests: unsafe locators, paired offsets, Parser identity,
  duplicate document/block/Chunk IDs, selector conflict/no-match, zero output,
  heading-only zero Chunks, rejected indexable zero Chunks, and source
  path/version mismatch.
- Markdown golden tests: text/order/IDs/token counts/headings/raw offsets,
  default and non-default workspace IDs, front matter, strict table delimiter
  width, text-only fallback without text loss, and an oversized local file that
  fails through `DocumentSizeError` before parsing.
- Migration-backed publication tests: multi-document atomicity, empty/tombstone
  snapshots, staged document/block/table round trips, complete vector manifest,
  same/different-source concurrency, cancellation, crash/restart, lease
  replacement, GC, and workspace isolation.
- Shared-graph regressions: deleted owner, active non-contributing owner,
  repeated update-away, final contributor deletion, concurrent same-ID CAS
  retry without repeated extraction, retry-manifest shrink/reappearance with
  exact post-commit GC claim despite rollback retention, and forbidden
  cross-source Chunk tombstone.
- Retrieval tests: uncommitted/stale pointers, pointer-domain transfer,
  isolated source-domain SQL selection, stale legacy evidence after pointer
  transfer, deterministic refill, active source logical document IDs, and
  collection loss behavior.
- Cutover tests: RAG routes/readiness remain unavailable before all four gates,
  latest completed migration is reused after restart, and a historical failed
  attempt followed by a later commit no longer blocks readiness.
- Full gate: Ruff, mypy, offline pytest, Alembic old-head/head round trip,
  deterministic evaluation, frontend checks, and the offline same-run
  legacy/source Chroma+SQLite P95 comparison.

### 7. Wrong vs Correct

Wrong:

```python
for document in parser.parse(source):
    delete_old_vectors(document.id)
    publish_document(document)

# Also wrong: aggregate shared graph evidence, then overwrite its pointer
# without checking whether another source published in between.

# Also wrong: delete the previous retry manifest before writing the next one.
delete_manifest(generation.id)
stage_manifest(current_attempt)

# Also wrong: let rollback retention re-protect failed/unpublished vectors.
for index, job in enumerate(all_pending_jobs):
    job.rollback_protected = index < keep_old

# Also wrong: load an operator-placed file without enforcing the upload cap.
raw_bytes = path.read_bytes()
```

Correct:

```python
snapshot = ingestion.prepare(source_locator)
generation = await repository.begin_source_generation(...)
await repository.stage_source_documents(generation=generation, documents=snapshot.prepared_documents)
await repository.stage_source_chunks(generation=generation, chunks=snapshot.chunks)
await repository.stage_source_vector_manifest(generation=generation, entries=manifest)
await write_flush_and_validate_vectors(manifest)
await repository.publish_source_generation(
    grant=grant,
    generation=vector_written,
    pointers=pointers,
    tombstones=tombstones,
    graph_baseline=graph.pointer_baseline,
)

# Only jobs created as rollback-protected participate in retention aging.
protected_jobs = [job for job in pending_jobs if job.rollback_protected]

with path.open("rb") as source:
    raw_bytes = source.read(MAX_MARKDOWN_BYTES + 1)
if len(raw_bytes) > MAX_MARKDOWN_BYTES:
    raise DocumentSizeError(...)

# Isolated source collections skip the guaranteed-empty legacy SQL branch.
await search_active_vectors(store=source_store, pointer_domain="source", ...)
```

## Scenario: Local PDF and CSV adapters with active diagnostics

### 1. Scope / Trigger

Use this contract when changing `.pdf` / `.csv` loading, parsing, generic Block
chunking, page/row provenance, or parse-warning visibility. These formats reuse
the same `IngestionService` and source Publisher as Markdown. The same contract
now also covers the `.txt` / `.xlsx` / `.docx` adapters added on 2026-08-02;
format-specific deltas live in the multimodal scenario below.

### 2. Signatures

```python
DocumentLibrary.upload(*, file_name: str, content: bytes, media_type: str | None)
PdfParser.parse(source: SourceFile) -> tuple[ParsedDocument, ...]
CsvParser.parse(source: SourceFile) -> tuple[ParsedDocument, ...]
AsyncGraphRepository.active_source_diagnostics(source_id) -> tuple[ParseDiagnostic, ...]
```

SQL stores diagnostics in `source_generation_diagnostics`, keyed by
`(workspace_id, source_generation_id, diagnostic_index)`.

### 3. Contracts

- One policy table owns extension, canonical media type, byte limit and text
  encoding: Markdown 2 MiB, TXT 2 MiB, PDF 50 MiB, CSV 20 MiB, XLSX 20 MiB,
  DOCX 50 MiB. XLSX/DOCX validate the ZIP (`PK\x03\x04`) magic; text formats
  require UTF-8 and normalize CRLF/CR to LF (Markdown and TXT).
- PDF is local PyMuPDF text extraction only: 500 pages and 20 MiB extracted
  UTF-8 text. Pure raster input raises `OCR_REQUIRED`; mixed input records
  `OCR_SKIPPED_PAGE`; blank input raises `EMPTY_DOCUMENT`.
- CSV is UTF-8/BOM, one document, one table Block per data row, deterministic
  delimiter selection from comma/semicolon/Tab/pipe, with one-based row spans.
- Non-Markdown Blocks use `document-block-v1` greedy whole-Block packing;
  only an oversized Block is token-windowed. Markdown retains its established
  policy identity and golden projection.
- Diagnostics are staged with source documents and become visible only through
  `sources.active_source_generation_id`; no warning blob is copied to sources.
- Active retrieval reads the persisted ordered Chunk spans and returns them on
  each diagnostic candidate. Evaluation aggregates all page/row locators for
  one candidate so multi-Block packing does not change rank semantics.

### 4. Validation & Error Matrix

| Condition | Required result |
| --- | --- |
| extension/media mismatch or invalid PDF signature | 422 before storage |
| invalid CSV encoding/dialect/header/row width | stable `CSV_*` code |
| PDF password/damage/raster-only/blank | `PDF_PASSWORD_REQUIRED` / `INVALID_PDF` / `OCR_REQUIRED` / `EMPTY_DOCUMENT` |
| any format resource limit | `SOURCE_LIMIT_EXCEEDED`; no active generation change |
| failed or uncommitted diagnostic generation | prior active diagnostics remain visible |

### 5. Good / Base / Bad Cases

- Good: a mixed PDF commits text chunks and ordered skipped-page warnings in
  the same source-generation visibility switch.
- Base: a header-only CSV produces one valid zero-Block document.
- Bad: infer a Parser from client media type alone, duplicate table prose, OCR
  during default tests, or expose diagnostics from the latest uncommitted row.

### 6. Tests Required

- In-memory PDF fixtures cover page order, title, table de-duplication, images,
  scan/blank/password/damage and every configured limit.
- CSV tests cover BOM, all four delimiters, quoted newlines, physical row
  numbers, headers, width, empty values/lines and row/column/cell limits.
- Migration-backed tests assert diagnostic ordering, workspace isolation,
  active-generation visibility, downgrade and re-upgrade.
- Retrieval/evaluation tests assert PDF page and CSV row gold without exact
  Chunk IDs; the offline perf result records separate PDF/CSV preparation P95.
- Full Markdown golden parity, source publication crash matrix, API/Zod/UI and
  offline full-suite checks remain mandatory.

### 7. Wrong vs Correct

Wrong: route `.pdf` to a PyMuPDF-specific Publisher or read warning state from
the newest source generation regardless of commit state.

Correct: select one Parser through the Registry, emit project-owned Blocks and
diagnostics, then read diagnostics by the active source-generation pointer.

## Scenario: Multimodal formats, vision channel, and asynchronous upload ingestion

### 1. Scope / Trigger

Use this contract when changing TXT/XLSX/DOCX parsing, PDF/DOCX image
understanding, the `VISION_*` configuration group, or the upload-driven
asynchronous ingestion runtime (`ingestion_jobs` + `IngestionCoordinator`).

### 2. Signatures

```python
class ImageDescriber(Protocol):  # backend.vision.contracts
    def describe(self, *, image_bytes: bytes, mime_type: str, hint: str) -> str: ...

OpenAICompatibleVisionDescriber(settings: VisionSettings)  # isolated sync client
PdfParser(image_describer, vision_budget, vision_max_image_bytes, vision_concurrency)
DocxParser(image_describer, vision_budget)
XlsxParser.parse(source) -> tuple[ParsedDocument, ...]  # one per non-empty sheet
TxtParser.parse(source) -> tuple[ParsedDocument, ...]

AsyncGraphRepository.enqueue_ingestion(*, file_name, job_id) -> str
AsyncGraphRepository.claim_ingestion_jobs(*, limit, claim_token) -> tuple[IngestionJobClaim, ...]
AsyncGraphRepository.complete_ingestion(*, job_id, claim_token) -> None
AsyncGraphRepository.fail_ingestion(*, job_id, claim_token, error_code) -> None
AsyncGraphRepository.requeue_stale_ingestions() -> int
AsyncGraphRepository.failed_ingestion_errors() -> dict[str, str]
IngestionCoordinator.start() / aclose() / run_once() -> int
```

### 3. Contracts

- The vision channel is fully isolated from the main `LLM_*` channel: separate
  `VISION_*` settings, separate sync OpenAI-compatible client, separate
  `VisionTemporaryError`/`VisionPermanentError` taxonomy. `VISION_ENABLED=false`
  (default) keeps PDF/DOCX behavior byte-identical to the offline baseline
  (`OCR_REQUIRED` / `OCR_SKIPPED_PAGE`).
- Vision text replaces images as plain prose Blocks (`[图片] ` prefix); image
  bytes never leave the Parser, never reach storage or vectors. Failures
  degrade to `[图片理解失败]` + `VISION_DESCRIBE_FAILED`; over-budget or
  oversized images record `VISION_IMAGE_SKIPPED`. Both codes are allowlisted
  in `PARSE_DIAGNOSTIC_CODES` and persist as generation diagnostics.
- Parser identity participates in the Redis parser-cache key, so enabling
  vision or switching `VISION_MODEL` must change `parser_version`
  (composition appends `-vision-<model>`); otherwise stale text-only parses
  would be served from cache.
- Vision calls run synchronously inside the Parser (the Parser already runs in
  `asyncio.to_thread`), bounded by a small ThreadPoolExecutor
  (`VISION_CONCURRENCY`, default 2) and `VISION_MAX_IMAGES_PER_SOURCE`
  (default 50) / `VISION_MAX_IMAGE_BYTES`.
- XLSX reads cached cell values only (`data_only=True`), never evaluates
  formulas. Each non-empty sheet is one logical document
  (`logical_key=sheet name`, `derive_sheet_document_id`); row-level table
  Blocks carry one-based physical row provenance like CSV.
- DOCX Heading styles feed `heading_path`; tables dedupe python-docx merged
  cell rows and fall back to `text_only` when the grid is ragged.
- Upload remains synchronous for validation/storage (422 matrix unchanged,
  HTTP 201), then enqueues one `ingestion_jobs` row. One open
  (pending/processing) job per `(workspace_id, file_name)` via partial unique
  index; duplicate uploads of different content still conflict at the file
  level before enqueue.
- `IngestionCoordinator` claims with a worker fencing token, prepares in a
  worker thread, then runs the existing `source_indexer` publication.
  `start()` requeues interrupted `processing` jobs (crash recovery); idempotency
  comes from the publication unchanged/lease semantics, not from the queue.
- `DocumentLibrary.list_async` overlays the newest failed job error onto
  summaries with no publication record, so ingestion failures surface as
  `failed` + stable error code instead of silent `not_indexed`.
- Parser-side failures map to stable job error codes: `DocumentParseError.code`
  verbatim, plus `UNSUPPORTED_DOCUMENT_TYPE` / `document_not_found` /
  `source_unavailable` / `ingestion_failed`.

### 4. Validation & Error Matrix

| Condition | Required result |
| --- | --- |
| vision disabled | offline behavior byte-identical; no vision diagnostics |
| vision describe failure / empty result | placeholder block + `VISION_DESCRIBE_FAILED`; document still `indexed` |
| over-budget or oversized image | skip + `VISION_IMAGE_SKIPPED` per image |
| raster-only PDF with vision | transcription blocks commit with page provenance |
| all-empty XLSX / empty DOCX | `EMPTY_DOCUMENT` parse error |
| malformed XLSX/DOCX zip | `XLSX_INVALID` / `DOCX_INVALID` |
| duplicate upload while a job is open | 409 conflict at file level; enqueue is idempotent |
| worker crash mid-job | `start()` requeues to pending; no duplicate index on recovery |

### 5. Good / Base / Bad Cases

- Good: upload returns 201 immediately; the coordinator converges the document
  to `indexed` (or `failed` + stable code) without a manual index call.
- Base: mixed PDF commits text blocks, vision blocks, and ordered page
  diagnostics in one generation switch.
- Bad: share the main LLM client/settings with the vision channel, let image
  bytes reach storage, run vision in default tests, or retry queue jobs with
  fresh content silently (upload conflict stays 409).

### 6. Tests Required

- Parser unit tests build fixtures in memory (openpyxl/python-docx/PyMuPDF);
  vision is always an injected fake (success/failure/budget paths).
- Migration-backed queue tests cover claim fencing, duplicate enqueue,
  stale recovery, and failure error overlays.
- Composition tests assert vision wiring and `-vision-<model>` parser versions.
- Offline full suite, ruff, and mypy stay mandatory; golden Markdown parity
  must not change.

