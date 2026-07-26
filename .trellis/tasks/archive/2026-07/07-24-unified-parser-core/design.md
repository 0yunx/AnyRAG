# 统一解析核心与 Markdown 兼容迁移设计

## Status

用户已逐段批准领域边界、数据流、错误与原子性、迁移回滚和测试矩阵。本设计采用“领域契约优先、分阶段替换”的方案 A。

## Scope

本设计只交付统一解析核心和现有 Markdown 的行为兼容迁移。它建立未来格式扩展所需的边界，但不实现 PDF、CSV、数据库、托管 Parser、OCR 或多模态能力，也不改变现有 API 或前端页面。

## Architecture

```text
DocumentLibrary / Reindex worker
                |
          SourceFileLoader
                |
          ParserRegistry
                |
          MarkdownParser
                v
       ParsedDocument[]
           TextBlock[]
                |
        DocumentChunker
                v
     PreparedSourceSnapshot
          /             \
 DirectNodePublisher   GraphPublisher
          \             /
       SourceGeneration commit
                |
     SQL active generation/pointers
                |
       retrieval visibility filter
```

`IngestionService.prepare()` is the only parse/validate/chunk entry point. It returns an immutable aggregate. Publishers receive that aggregate and publication context; they cannot reload or reinterpret the source.

## Domain Contracts

Framework-neutral values live in `src/backend/core/documents.py`. Parser Protocol and Registry live in `src/backend/parsers/contracts.py` and `src/backend/parsers/registry.py`; the Markdown implementation lives in `src/backend/parsers/markdown_parser.py`. The shared chunker lives in `src/backend/chunkers/document_chunker.py`. Existing modules may temporarily re-export compatibility names during staged migration, but new production imports use these canonical modules.

### SourceFile

`SourceFile` is an immutable file snapshot produced after safe path resolution and bounded reading.

| Field | Contract |
| --- | --- |
| `workspace_id` | explicit workspace scope |
| `source_id` | stable digest of workspace plus normalized source locator, independent of content |
| `file_name` | one safe display filename |
| `relative_path` | normalized POSIX path relative to the workspace document root; never absolute |
| `media_type` | normalized media type such as `text/markdown` |
| `content` | exact bounded source bytes |
| `content_hash` | SHA-256 of exact source bytes |
| `source_version` | local files use `content_hash`; future connectors may supply a typed external version |

The loader does not decode Markdown and does not assign a logical document identity.

### Parser Protocol and Registry

```python
class Parser(Protocol):
    parser_id: str
    parser_version: str
    supported_media_types: tuple[str, ...]
    supported_extensions: tuple[str, ...]

    def parse(self, source: SourceFile) -> tuple[ParsedDocument, ...]: ...
```

Registry construction is explicit in `composition.py`. Media types and extensions are normalized at registration. Two Parsers cannot own the same exact selector. Resolution must yield exactly one Parser; otherwise it raises a typed Registry error before parsing. Registry failure never falls through to another Parser.

### ParsedDocument

| Field | Contract |
| --- | --- |
| `document_id` | stable digest of `source_id` plus `logical_key`; Markdown preserves its current ID |
| `source_id` | owning source |
| `logical_key` | stable Parser-owned key unique within one source; Markdown uses a fixed single-document key |
| `title` | optional logical title, separate from heading path; Markdown source rule defined in Markdown Migration |
| `parser_id` / `parser_version` | exact producer identity |
| `content_hash` | deterministic logical-document content identity; equals source content hash for Markdown |
| `blocks` | ordered immutable `TextBlock` sequence |

Document IDs must be unique within a prepared snapshot. Parser output order is meaningful and preserved. Zero documents is valid. Empty Markdown produces one `ParsedDocument` whose blocks may have no indexable content.

### TextBlock and Provenance

`TextBlock` contains `block_id`, zero-based `block_index`, a closed `kind` value, faithful text, `heading_path`, one or more typed `SourceSpan` values and optional table data.

The initial block kinds cover Markdown behavior already present: prose, heading, fenced code, indented code, list, quote, table, HTML and blank/structural content where required for exact offsets. `SourceSpan` carries `source_id`, safe relative locator, optional one-based `page_number`, and optional half-open character offsets. Markdown spans always use raw character offsets and no page number.

Table blocks carry a `TableData` value with an explicit `structured` or `text_only` state. Structured tables contain ordered headers and rectangular ordered rows. A table with escapes, inline syntax or inconsistent cells that cannot be parsed without guessing remains `text_only`; its faithful text is still indexed. Reliable parsing uses strict GFM rules: the header row and every data row are `|`-delimited with a consistent cell count, the second row is a delimiter line (`---|:--|` and the like), and there are no escaped pipe characters (`\|`) or inline-syntax interference; any violation downgrades to `text_only` without losing faithful text.

### Chunk

The shared `Chunk` replaces `MarkdownChunk` as the only project-to-index boundary. It retains all current fields and invariants: `document_id`, `chunk_id`, `chunk_index`, exact nonblank text, safe source path, content hash, chunking policy version, positive token count, heading path and raw half-open offsets. It additionally carries `source_id`, source version, contributing block IDs and typed source spans.

For Markdown, document ID, Chunk ID, text, token count, heading path and offsets remain identical. The new source/block provenance is additive. A Chunk may refer to multiple source spans in future formats, while the current primary start/end fields remain available for API compatibility.

### PreparedSourceSnapshot

`PreparedSourceSnapshot` contains one `SourceFile`, resolved Parser identity, current chunking policy identity and ordered prepared documents. Each prepared document pairs one `ParsedDocument` with its ordered chunks. Construction validates:

- every parsed document belongs to the source;
- document and block IDs are unique;
- block/chunk indexes are contiguous and ordered;
- source spans are safe and internally valid;
- Chunk document/source references match their owner;
- no nonblank indexable document silently yields invalid chunks.

It is the only input to both Publishers and the source-generation coordinator.

## Markdown Migration

`MarkdownParser` decodes the exact source bytes as UTF-8 and maps the existing line scanner into typed blocks. Existing `scan_markdown_lines`, `clean_markdown`, tokenizer validation, section packing, block splitting and token windows are reused or moved without semantic edits.

The shared `DocumentChunker` consumes typed blocks. During migration, characterization tests run the old and new entry points over the same corpus and compare the complete Chunk projection. Temporary compatibility functions may translate old test fixtures, but production workflows must not keep `MarkdownDocument` or `MarkdownChunk` as their source of truth.

Markdown table structure is additive. The faithful table text continues through the same cleaning and Chunk text path. Structured cells never feed or rewrite Embedding text.

`ParsedDocument.title` for Markdown is the text of the first H1 in document order; when no H1 is present it is None. YAML front matter is not parsed specially; if present it is treated as ordinary prose by the existing cleaning rules, and the golden regression corpus includes front-matter samples to lock this behavior.

## Data Flow

1. `DocumentLibrary` resolves a requested Markdown file inside its workspace root.
2. The source loader reads bounded bytes once and returns `SourceFile`.
3. `ParserRegistry` resolves `MarkdownParser` exactly once.
4. The Parser returns ordered `ParsedDocument` values and typed blocks.
5. `IngestionService.prepare()` validates all Parser output and invokes the injected shared chunker once per logical document.
6. Detail projection reads the prepared aggregate without its own Markdown path.
7. Direct and graph Publishers receive the same aggregate. They may derive storage-specific records but cannot alter text, identity or provenance.
8. The source-generation coordinator publishes all logical documents as one source snapshot.

Delete is also source-scoped. A tombstone generation contains zero prepared documents and no Chunk pointers, but it may publish entity/relation pointers re-aggregated from other active sources. It publishes atomically and only then removes the explicit local file according to the existing single-file safety rule.

## Source-Level Publication

### Persistence Shape

An additive migration introduces source-owned state and generation records. A source state is keyed by workspace and `source_id`, stores its safe locator, active source generation, current version, parser identity, schema identities, status and last safe error code. A source generation stores its fencing token, state, expected document/chunk counts and commit timestamps.

`source_documents` and `source_blocks` persist every logical document identity, title, Parser identity, ordered block, typed source span/page number and conservative table state under one source generation. Source-owned Chunk rows retain `document_id` as the source-ownership join key for the approved Q5 compatibility shape, while the additive `logical_document_id`, contributing-block IDs and source spans preserve the actual logical-document identity and provenance. A source-generation vector manifest records every physical Chunk/entity/relation vector before upsert so failed or abandoned generations can enqueue exact GC work.

Existing document-generation history remains for rollback compatibility, but new visibility is determined by the active source generation. A logical document removed from a newer snapshot disappears when the source pointer switches; no per-document publish loop is allowed. Cutover counts use the committed `source_documents` and active source-owned Chunk rows, not only expected-count declarations.

Reindex job items become source-owned internally. Because Markdown is one source to one document, the existing reindex API still accepts and returns `document_id`; the service resolves it to `source_id` before claiming work.

### Slice 3b Contracts

Resolved by grill-me on 2026-07-25. These decisions govern the deferred
slice 3b (`stage_source_chunks`, full atomic `publish_source_generation`,
active-pointer validation reads). The nullable migration in this commit
ships independently of these contracts; they land with the staging code.

**Q2 — Migration shape.** The nullable migration does exactly one thing:
make `chunks.generation_id` nullable while keeping the
`document_generations.generation_id` foreign key (NULL now allowed).
No parallel unique constraint or lookup index for source-owned chunks is
added in this migration; `uq_chunk_source_generation (workspace_id,
source_generation_id, chunk_id)` and `ix_chunk_source_active_lookup
(workspace_id, source_id, source_generation_id)` land together with
`stage_source_chunks` in the next round. Existing `uq_chunk_generation_id`
and `ix_chunk_active_lookup` stay untouched (additive; the document path
keeps working through §9 cutover).

**Q3 — Staging column strategy.** A source-owned `ChunkRecord` writes
`source_generation_id = sg_id` and leaves `generation_id = NULL`. `stage_source_chunks`
deletes stale rows by `(workspace_id, source_generation_id)` before writing,
mirroring `store_chunks`'s `(workspace_id, generation_id)` delete. A row
belongs to exactly one generation domain (document or source), never both.

**Q4 — Helper reuse vs variants.** `_activate_aggregate_revision` and
`_tombstone_logical_record` are reused verbatim — they never touch
`generation_id`, only `(workspace, vector_kind, logical_id)` keys and
aggregate revisions. A single new `_publish_source_pointer` is added,
structurally identical to `_publish_pointer` but writing
`VectorPointer.source_generation_id` instead of `generation_id` and clearing
`generation_id`. The legacy `_publish_pointer` symmetrically clears
`source_generation_id`, so one pointer belongs to exactly one generation
domain. No source variants of the other two helpers: they would be
byte-for-byte duplicates.

**Q5 — `chunk_pk` hash key.** Source-owned chunk primary key is
`stable_hash(f"{workspace_id}\0{source_generation_id}\0{chunk_id}")`. The
`document_id`-slot on the row is filled with `source_id` per the source-key
convention. The document path keeps `stable_hash(f"{workspace_id}\0{generation_id}\0{chunk_id}")`,
so the two pk namespaces are disjoint by construction (document ids and
source-generation ids are independent uuid hex spaces).

**Q6 — `publish_source_generation` full signature.** Extended to
`publish_source_generation(*, grant: SourceLeaseGrant, generation:
SourceGenerationSnapshot, pointers: Sequence[VectorPointerUpdate],
tombstones: Sequence[VectorTombstone] = (), gc_retention: timedelta =
timedelta(hours=24))`, structurally parallel to `publish_generation`. Body:
`for pointer: _publish_source_pointer(...) + _activate_aggregate_revision(...)`,
`for tombstone: _tombstone_logical_record(...)`, then atomically advance
`sources.active_source_generation_id` / version / parser / schema identity
and set `source_generations.state = "COMMITTED"`. Pointer switching and
source-state commit share one fenced transaction (no split-step variant).
`pointers` remains required; empty/tombstone snapshots pass `()` explicitly.
Before mutation, publication verifies staged Chunk count/IDs against Chunk
pointers, rejects duplicate/conflicting operations, and requires every removed
active source pointer to appear in `tombstones`. Every tombstone must also name
a pointer owned by that same active source generation; a source publication
cannot delete another source's pointer by supplying an extra tombstone.

**Q7 — Active-pointer validation read.** `validate_source_pointers(*,
source_id) -> SourcePointerAudit` is a read-only probe: reads
`sources.active_source_generation_id`, scans `vector_pointers` for rows
in the source domain whose `source_generation_id != active`, returns a
full drift count plus a separately bounded, deterministically ordered sample.
It does not repair; repair stays with
`recover_abandoned_source_generations` (slice 3a) or manual intervention.
Not wired into `current_source_state` (that stays a lightweight metadata
read). This contract is recorded here; the code lands in the same round as
`stage_source_chunks`, since only then are there real source-owned pointer
rows to audit.

**Q8 — §8 retrieval dependency boundary.** The nullable migration in this
commit ships with zero retrieval dependency: it produces no source-owned
rows, so retrieval (still reading the `document_generations` domain) is
unaffected. The §8 hard dependency point is precisely when the next round
lands `publish_source_generation` (full) + `stage_source_chunks` — that is
when source-owned pointers first enter `vector_pointers`, and retrieval
must learn to read `source_generation_id`. Coupling the schema migration to
retrieval changes would fuse two independently verifiable increments; the
boundary is kept sharp.

### Slice 3c Implementation Notes (2026-07-25)

`stage_source_chunks`, the full `publish_source_generation`, `_publish_source_pointer`,
`validate_source_pointers`, and the parallel `uq_chunk_source_generation` /
`ix_chunk_source_active_lookup` constraints all landed in this round, matching
the Q2-Q7 contracts verbatim. Three clarifications worth recording:

- **`ix_chunk_source_active_lookup` column choice.** The index is on
  `(workspace_id, document_id, source_generation_id)`, not
  `(workspace_id, source_id, source_generation_id)`. There is no `source_id`
  column on `chunks`; per Q5 the `document_id` slot holds `source_id` for
  source-owned rows, so the index serves active-generation chunk lookups keyed
  by `(workspace, source_id, active_source_generation_id)`. Document-owned rows
  carry `NULL source_generation_id` and never match this lookup path.
- **Publication completeness and pointer ownership.** `pointers` remains a
  required argument; zero-Chunk and tombstone snapshots pass `()` explicitly.
  The publish transaction compares staged Chunk count/IDs with Chunk pointer
  count/IDs, rejects duplicate or conflicting pointer operations, and requires
  removed active source pointers to be tombstoned while rejecting tombstones
  outside that active source generation. `_publish_source_pointer` clears
  legacy `generation_id`, while `_publish_pointer` clears
  `source_generation_id`, preventing one row from remaining active in both
  generation domains.
- **§8 retrieval hard-dependency boundary (Q8) preserved.** Slice 3c writes
  source-owned pointer rows into `vector_pointers` but does NOT teach retrieval
  to read `source_generation_id`. Retrieval still reads the
  `document_generations` domain. The §8 hard-dependency point is now live
  (source-owned pointer rows exist after `publish_source_generation`), so the
  next round MUST teach retrieval to filter by the active source generation
  before enabling the source-owned read path.

### Tombstone Graph-Pointer Correction (2026-07-26)

The original Q6 shorthand that tombstone generations publish no pointers was
too strong. Deleting one of two sources that share an entity must publish a new
entity/relation aggregate from the remaining active evidence. The corrected
contract is:

- a tombstone generation never publishes Chunk pointers;
- it may publish entity/relation pointers re-aggregated from other active sources;
- graph pointers owned by an active deleted-source generation remain visible,
  while that source's Chunk evidence is not visible;
- a source generation carries forward graph pointers owned by its prior active
  generation even when that source no longer contributes the logical ID;
- deleting the final contributing source may tombstone a graph pointer owned by
  another source only when an authoritative SQL evidence query proves the owner
  and every other active source have no remaining evidence;
- Chunk pointers can never be tombstoned across source ownership.

### State Machine

Concurrency boundary: concurrent uploads for the same `workspace_id + source_id` must serialize — a later request waits or fails and must not interleave generation writes — while uploads for different `source_id` values may proceed in parallel. The lease/fencing steps below enforce this.

1. Acquire a source lease using workspace, `source_id`, owner and fencing token.
2. Read the immutable source snapshot while the lease owns publication ordering.
3. Record an attempt and prepare the complete snapshot before vector mutation.
4. If source version, Parser version, chunk policy and storage identities equal the active state, mark unchanged and stop.
5. Create a `PREPARING` source generation and stage all logical documents, block provenance/table state and chunks.
6. Build and persist the complete physical-vector manifest, then write all direct and graph vector records, flush, and read them back.
7. Transition to `VECTOR_WRITTEN` only after every required record is verified.
8. In one fenced SQL transaction, set all active pointers, tombstone removed logical IDs, advance source version/cursor and commit the source generation.
9. Queue replaced physical vectors for rollback-protected GC and release the lease.

Before step 8, failures leave the previous source generation query-visible. Explicit failure, cancellation and restart recovery mark abandoned `PREPARING` or `VECTOR_WRITTEN` generations `FAILED` and enqueue every manifested physical vector for immediate, non-rollback-protected GC. A crash after the publish transaction observes the new `COMMITTED` source snapshot and must not revert only part of it. Lease-release failure after commit is logged but cannot change a successful publication result; the lease remains bounded by TTL.

Recovery treats a missing, expired, or different-fencing-token source lease as
abandonment, so a replacement worker cannot keep an older generation in
`PREPARING`. Startup, periodic and administrator recovery process both retained
document generations and source generations because the recovery-backlog probe
counts both domains.

### Direct Vector Visibility

The old synchronous sequence `delete_document -> insert_nodes -> mark_indexed` is removed. Direct TextNodes include safe source-generation metadata. Retrieval oversamples when necessary and accepts a hit only when SQL confirms its physical/logical record belongs to the active source generation, matching the existing graph pointer-validation principle. New vectors may physically exist before commit but are not query-visible; old vectors remain visible until commit and are collected later.

The generic node adapter accepts a `Chunk` plus publication context, validates both and produces exactly one TextNode. The node text is exact Chunk text. Nested domain values such as heading paths and source spans are serialized deterministically into Chroma-safe scalar strings. The adapter never parses or chunks.

## Error Model

Errors are typed by stage:

- source name/path/read/encoding/size failures;
- Parser registration, conflict and no-match failures;
- Parser decode or structural failures;
- parsed-document, block, table and provenance validation failures;
- tokenizer and Chunk postcondition failures;
- source lease/fencing conflicts;
- SQL staging/publication and vector write/readback failures.

Errors retain chained causes internally but expose safe stage codes. Logs may include workspace-safe identifiers, `source_id`, Parser ID/version, generation ID and error code. They must not include absolute paths, document text, provider credentials or arbitrary Parser metadata. Existing API mappings for Markdown names, missing files, invalid UTF-8, size, busy state and indexing failure remain unchanged.

## Migration and Rollback

1. Apply an additive Alembic migration after `20260721_markdown_chunk_metadata`. Do not drop old tables, columns or collection records.
2. Introduce an ingestion schema version and node/vector schema version independent of the Markdown chunking policy. Collection identities change because storage compatibility changed; Markdown rule versions do not change unless a characterization test proves an intentional semantic change.
3. Before serving through the new read path, enter an operational maintenance window and queue one idempotent `migration:unified-parser-v1` job for every Markdown source.
4. Reuse existing worker claim tokens, heartbeat, retries and crash recovery. Each item atomically publishes one source.
5. Require all items to succeed before switching the single active read path. The objective all-passed gate requires all four: (a) every migration item is `committed`; (b) source/document/chunk counts match the pre-migration counts exactly; (c) the Markdown golden regression passes; (d) there is no `FAILED` source generation. During the maintenance window the migration exposes per-source status, a progress count and a failed-source list so operators can locate failures.
6. Leave old application tables and vector collections intact. A failed migration remains in maintenance and resumes, or the deployment selects the previous code/read path. There is no normal-operation dual-read or dual-write.
7. Deletion of legacy storage and compatibility code is a separate, explicitly reviewed cleanup task.

### Maintenance-Window Runbook

1. Back up the SQLite database and Chroma directory, stop document mutations, and apply `uv run alembic upgrade head`.
2. Startup calls `reconcile_unified_sources()` with requester `migration:unified-parser-v1`; repeated startup reuses the same active job. Reindex items keep the external `document_id` but persist and fence the resolved `source_id`.
3. Monitor `ReindexCoordinator.status(job_id)` for item progress and `cutover_status(job_id, golden_parity_passed=...)` for per-source state, committed/failed counts and the failed-source list.
4. Run the checked-in Markdown golden regression and pass its result into the cutover status. Enable the unified read path only when `ready` is true: every item succeeded, actual legacy/unified source-document-Chunk counts match, golden parity passed, and no failed source generation exists.
5. If any gate fails, remain in maintenance, fix/retry the fenced job, and rerun the four gates. Do not dual-read or dual-write.
6. Rollback selects the previous application/read path and retained legacy collections/tables. Schema downgrade is optional and must be tested on a copy; it discards only source-owned rows introduced after the legacy head.

The slice 3c migration downgrade discards only source-owned Chunk rows
(`generation_id IS NULL` with a non-NULL `source_generation_id`) before the
slice 3b downgrade restores `chunks.generation_id` to NOT NULL. Legacy
document-generation Chunk rows remain intact; the previous code cannot consume
the discarded source-owned rows.

## Test Strategy

### Contract and Registry

- validate every domain invariant, deterministic ID and safe provenance mapping;
- cover Parser registration conflicts, duplicate selectors, no match, invalid declarations and preserved output order;
- cover zero documents, duplicate logical keys and malformed source spans;
- verify structured and text-only tables without text loss.

### Markdown Golden Regression

Use a checked-in, non-sensitive corpus covering preamble/headings, fenced pseudo-headings, code, HTML, tables with and without edge pipes, lists with continuation lines, invisible controls, repeated prose, blank and heading-only files, YAML front matter, Unicode and token-window overlap. Compare old and new full Chunk projections and TextNode metadata byte-for-byte where scalar encoding is unchanged.

### Workflow and Publication

- spies prove source load, Parser resolution, Parser invocation and chunking occur once;
- detail, direct and graph paths receive the same prepared object and exact Chunk instances;
- a synthetic Parser emits two logical documents to test full-source publication;
- a crash matrix covers SQL begin/stage/transition/publish, Embedding, direct and graph upsert/flush/readback, lease loss, cancellation and post-commit crash;
- assertions inspect a restarted repository, active source generation, all pointers, query-visible chunks and cursor/version state;
- stale vectors remain physically possible but never query-visible.

### Migration and Compatibility

- upgrade a temporary database from `20260721_markdown_chunk_metadata` to the new head;
- seed legacy Markdown state, run/restart the migration job and verify resumability plus schema/collection isolation;
- assert old tables and collections remain available for rollback;
- run current API, frontend schema, workspace isolation, upload, detail, delete and reindex tests unchanged or with equivalent fixtures.

### Performance Non-Regression

On the golden corpus, single-document ingestion wall-clock P95 must not regress by more than 20% and retrieval P95 by more than 10% relative to the pre-migration baseline. There is no absolute threshold; the comparison is environment-relative to avoid false failures on CI noise.

The historical baseline contains no retrieval sample. The executable offline
gate therefore runs ephemeral Chroma and migrated temporary SQLite in one
process, comparing the exact retained legacy document-pointer query with the
source-generation pointer query over identical synthetic vectors. The CLI exits
non-zero on either threshold breach. Legacy/source Chunk predicates remain
separate indexable `UNION ALL` branches rather than a dual outer-join `OR` hot
path.

### Final Contract Corrections (2026-07-26)

- Markdown document identity is `sha256(file_name)` in the default workspace
  and `sha256(workspace_id + "\0" + file_name)` elsewhere; Parser, document
  library and migration reconciliation share one helper.
- Strict structured tables require the delimiter width to equal the header
  width in addition to consistent data rows. Width mismatch is `text_only`.
- SourceSpan offsets are paired; Chunk content/policy identity, non-negative
  offsets and snapshot source path/version are validated before publication.
- Source lease conflict preserves the existing document API 409 response.

### Quality Gate

Run offline `ruff`, `mypy`, full pytest, Alembic head/upgrade tests, deterministic fixture evaluation, the performance non-regression comparison and frontend format/lint/typecheck/test/build. Default verification must not read provider credentials or contact a network.

## Trade-Offs

- Source-level generations add persistence work now, but they prevent CSV/database adapters from reintroducing partial per-document publication later.
- Keeping current Markdown IDs while changing storage schema identity makes behavior comparison precise and still isolates incompatible collections.
- Retaining old storage consumes temporary disk space, but provides a practical rollback point without a runtime dual-read layer.
- Strong typed provenance is more verbose than a metadata dict, but it makes SQLite, vector and API projections reviewable and prevents accidental sensitive-field propagation.
