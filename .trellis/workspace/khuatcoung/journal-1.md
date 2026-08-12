# Journal - khuatcoung (Part 1)

> AI development session journal
> Started: 2026-07-15

---



## Session 1: Bootstrap RAG MVP guidelines

**Date**: 2026-07-15
**Task**: Bootstrap RAG MVP guidelines
**Branch**: `master`

### Summary

Established backend MVP conventions for FastAPI, LlamaIndex, LangChain agents, ChromaDB, SQLite, Markdown-only ingestion, provider configuration, errors, logging, and tests; documented frontend as intentionally deferred.

### Main Changes

- Detailed change bullets were not supplied; see the summary above.

### Git Commits

(No commits - planning session)

### Testing

- Validation was not recorded for this session.

### Status

[OK] **Completed**

### Next Steps

- None - task complete


## Session 2: 完成 AnyRAG MVP 设计契约

**Date**: 2026-07-16
**Task**: 完成 AnyRAG MVP 设计契约
**Branch**: `master`

### Summary

完成 LlamaIndex、Markdown 摄取、Embedding/Chroma/SQLite、FastAPI 与应用配置设计；固定 SiliconFlow OpenAI-compatible 接口、BAAI/bge-m3、本地 Chroma 与 SQLite 配置边界；pytest 设计延后。

### Main Changes

- Detailed change bullets were not supplied; see the summary above.

### Git Commits

| Hash | Message |
|------|---------|
| `ad9f556` | (see git log) |

### Testing

- Validation was not recorded for this session.

### Status

[OK] **Completed**

### Next Steps

- None - task complete


## Session 3: Persistent indexing MVP

**Date**: 2026-07-16
**Task**: Persistent indexing MVP
**Branch**: `master`

### Summary

Implemented typed configuration and dependency composition, validated OpenAI-compatible BGE-M3 embeddings, persistent Chroma compatibility checks, Alembic-backed SQLite indexing attempts, and retryable LlamaIndex indexing coordination. Added offline tests and updated the backend storage contract.

### Main Changes

- Detailed change bullets were not supplied; see the summary above.

### Git Commits

| Hash | Message |
|------|---------|
| `1ae413f` | (see git log) |

### Testing

- Validation was not recorded for this session.

### Status

[OK] **Completed**

### Next Steps

- None - task complete


## Session 4: Verify LangChain agent chat MVP

**Date**: 2026-07-16
**Task**: Verify LangChain agent chat MVP
**Branch**: `master`

### Summary

Resumed the LangChain agent chat task, reviewed the Agent-to-RAG boundary, and completed Ruff, mypy, and offline pytest verification (30 passed).

### Main Changes

- Detailed change bullets were not supplied; see the summary above.

### Git Commits

| Hash | Message |
|------|---------|
| `eab855e` | (see git log) |

### Testing

- Validation was not recorded for this session.

### Status

[OK] **Completed**

### Next Steps

- None - task complete


## Session 5: Add Cohere RAG reranking

**Date**: 2026-07-16
**Task**: Add Cohere RAG reranking
**Branch**: `master`

### Summary

Implemented mandatory Cohere reranking with configurable candidate limits, distinct network and service errors, safe API validation, offline tests, and synchronized RAG/API contracts.

### Main Changes

- Detailed change bullets were not supplied; see the summary above.

### Git Commits

| Hash | Message |
|------|---------|
| `0794507` | (see git log) |

### Testing

- Validation was not recorded for this session.

### Status

[OK] **Completed**

### Next Steps

- None - task complete


## Session 6: Add LangChain agent prompt template

**Date**: 2026-07-16
**Task**: Add LangChain agent prompt template
**Branch**: `master`

### Summary

Added the project-owned LangChain ChatPromptTemplate for the grounded Agent, rendered it to a SystemMessage for create_agent, and verified the template path with offline tests.

### Main Changes

- Detailed change bullets were not supplied; see the summary above.

### Git Commits

| Hash | Message |
|------|---------|
| `fc1f388` | (see git log) |

### Testing

- Validation was not recorded for this session.

### Status

[OK] **Completed**

### Next Steps

- None - task complete


## Session 7: Add local RAG invocation tracing

**Date**: 2026-07-16
**Task**: Add local RAG invocation tracing
**Branch**: `master`

### Summary

Added local JSON invocation records for LangChain model calls and LlamaIndex RAG workflow stages, explicit request correlation, streaming aggregation, configuration, documentation, and offline tests.

### Main Changes

- Detailed change bullets were not supplied; see the summary above.

### Git Commits

| Hash | Message |
|------|---------|
| `0b72e13` | (see git log) |

### Testing

- Validation was not recorded for this session.

### Status

[OK] **Completed**

### Next Steps

- None - task complete


## Session 8: Build local RAG debug console

**Date**: 2026-07-17
**Task**: Build local RAG debug console
**Branch**: `master`

### Summary

Added local document and trace APIs, a React/Tailwind debug console, responsive browser-tested layouts, and synchronized project specifications.

### Main Changes

- Detailed change bullets were not supplied; see the summary above.

### Git Commits

| Hash | Message |
|------|---------|
| `68c171f` | (see git log) |
| `a75e080` | (see git log) |
| `03b2e17` | (see git log) |

### Testing

- Validation was not recorded for this session.

### Status

[OK] **Completed**

### Next Steps

- None - task complete


## Session 9: Separate backend and frontend hosting

**Date**: 2026-07-18
**Task**: Separate backend and frontend hosting
**Branch**: `master`

### Summary

Removed FastAPI frontend static hosting and SPA fallback, added API-only route regression coverage, corrected startup documentation, and synchronized backend/frontend specs.

### Main Changes

- Detailed change bullets were not supplied; see the summary above.

### Git Commits

| Hash | Message |
|------|---------|
| `315e0f8` | (see git log) |
| `b5d1e5e` | (see git log) |

### Testing

- Validation was not recorded for this session.

### Status

[OK] **Completed**

### Next Steps

- None - task complete


## Session 10: Make document deletion explicit

**Date**: 2026-07-18
**Task**: Make document deletion explicit
**Branch**: `master`

### Summary

Made Markdown deletion discoverable with row-scoped pending state and responsive action layout, added frontend interaction tests plus backend route/workflow deletion coverage, and synchronized project specs.

### Main Changes

- Detailed change bullets were not supplied; see the summary above.

### Git Commits

| Hash | Message |
|------|---------|
| `84364ed` | (see git log) |
| `2229fdc` | (see git log) |

### Testing

- Validation was not recorded for this session.

### Status

[OK] **Completed**

### Next Steps

- None - task complete


## Session 11: Entity relation graph indexing

**Date**: 2026-07-19
**Task**: Entity relation graph indexing
**Branch**: `master`

### Summary

Implemented workspace-scoped async SQL graph persistence, independent Chroma chunk/entity/relation stores, extraction and aggregation, crash-safe fenced indexing and tombstone deletion, mixed retrieval diagnostics, reranker fallback, health/recovery endpoints, frontend retrieval controls, migrations, and focused verification. Backend ruff/mypy and focused tests passed; frontend format/lint/typecheck/tests/build passed. Full pytest temp-directory checks and uv.lock offline resolution remain environment-limited.

### Main Changes

- Detailed change bullets were not supplied; see the summary above.

### Git Commits

| Hash | Message |
|------|---------|
| `11ffc05` | (see git log) |

### Testing

- Validation was not recorded for this session.

### Status

[OK] **Completed**

### Next Steps

- None - task complete


## Session 12: Complete persistence and LLM reliability subtasks

**Date**: 2026-07-19
**Task**: Complete persistence and LLM reliability subtasks
**Branch**: `master`

### Summary

Completed and verified workspace-scoped async persistence, generation GC recovery, and classified retry with validated content-addressed caching for extraction, summaries, and keywords.

### Main Changes

- Detailed change bullets were not supplied; see the summary above.

### Git Commits

| Hash | Message |
|------|---------|
| `869ecd8` | (see git log) |
| `859f33f` | (see git log) |

### Testing

- Validation was not recorded for this session.

### Status

[OK] **Completed**

### Next Steps

- None - task complete


## Session 13: Health admin and resumable reindex

**Date**: 2026-07-19
**Task**: Health admin and resumable reindex
**Branch**: `master`

### Summary

Added complete dependency readiness, authorized recovery/GC/rebuild/reindex APIs, portable SQL-fenced resumable reindex workers, and the operations console with offline and responsive verification.

### Main Changes

- Detailed change bullets were not supplied; see the summary above.

### Git Commits

| Hash | Message |
|------|---------|
| `03005d6` | (see git log) |

### Testing

- Validation was not recorded for this session.

### Status

[OK] **Completed**

### Next Steps

- None - task complete


## Session 14: Complete recovery and live verification

**Date**: 2026-07-19
**Task**: Complete recovery and live verification
**Branch**: `master`

### Summary

Added deterministic crash/restart coverage for SQL and vector publication, workspace and GC fencing checks, stale pointer refill and collection degradation tests, plus explicitly gated offline-safe provider smoke tests. Added request-correlated recovery API errors and documented the complete Ruff quality gate excluding Trellis-managed scripts.

### Main Changes

- Detailed change bullets were not supplied; see the summary above.

### Git Commits

| Hash | Message |
|------|---------|
| `17bedcf` | (see git log) |

### Testing

- Validation was not recorded for this session.

### Status

[OK] **Completed**

### Next Steps

- None - task complete


## Session 15: Graph-aware retrieval expansion

**Date**: 2026-07-20
**Task**: Graph-aware retrieval expansion
**Branch**: `master`

### Summary

Implemented SQL-authoritative one-hop graph expansion, restricted vector and weighted chunk selection, structured graph prompt budgets, additive API diagnostics, configuration, tests, documentation, and ignored generated pytest directories.

### Main Changes

- Detailed change bullets were not supplied; see the summary above.

### Git Commits

| Hash | Message |
|------|---------|
| `3d2095b` | (see git log) |
| `061bd94` | (see git log) |

### Testing

- Validation was not recorded for this session.

### Status

[OK] **Completed**

### Next Steps

- None - task complete


## Session 16: Backend FastAPI executable entry

**Date**: 2026-07-20
**Task**: Backend FastAPI executable entry
**Branch**: `master`

### Summary

Added backend.main Uvicorn entry on 127.0.0.1:8000, fixed the runtime GraphGcRunner composition import, documented the startup command, and added offline regression coverage. Ruff, mypy, and 139 backend tests pass.

### Main Changes

- Detailed change bullets were not supplied; see the summary above.

### Git Commits

| Hash | Message |
|------|---------|
| `81a7b7d` | (see git log) |

### Testing

- Validation was not recorded for this session.

### Status

[OK] **Completed**

### Next Steps

- None - task complete


## Session 17: Harden Markdown chunking and cleaning

**Date**: 2026-07-21
**Task**: Harden Markdown chunking and cleaning
**Branch**: `master`

### Summary

Implemented deterministic BGE-M3 token chunking, offset-mapped Markdown cleaning, structure-aware parsing, provenance persistence, policy reindexing, API metadata, and regression coverage.

### Main Changes

- Detailed change bullets were not supplied; see the summary above.

### Git Commits

| Hash | Message |
|------|---------|
| `3bce403` | (see git log) |

### Testing

- Validation was not recorded for this session.

### Status

[OK] **Completed**

### Next Steps

- None - task complete


## Session 18: RAG retrieval quality baseline

**Date**: 2026-07-21
**Task**: RAG retrieval quality baseline
**Branch**: `master`

### Summary

Added independent retrieval diagnostics, shared answer context budgeting, deterministic evaluation metrics, optional Ragas integration, fixed evaluation fixtures, and regression coverage.

### Main Changes

- Detailed change bullets were not supplied; see the summary above.

### Git Commits

| Hash | Message |
|------|---------|
| `5571ce5` | (see git log) |

### Testing

- Validation was not recorded for this session.

### Status

[OK] **Completed**

### Next Steps

- None - task complete


## Session 19: LightRAG frontend migration

**Date**: 2026-07-24
**Task**: LightRAG frontend migration
**Branch**: `master`

### Summary

Migrated the AnyRAG frontend to a compact LightRAG-style user/admin workspace, added decoded retrieval and API-doc flows with regression coverage, and removed the obsolete query workbench.

### Main Changes

- Detailed change bullets were not supplied; see the summary above.

### Git Commits

| Hash | Message |
|------|---------|
| `341e107` | (see git log) |

### Testing

- Validation was not recorded for this session.

### Status

[OK] **Completed**

### Next Steps

- None - task complete

## Session 20: unified-parser-core — characterization baseline + domain contracts

**Date**: 2026-07-25
**Task**: `07-24-unified-parser-core` (child of `07-24-unified-document-parsing`)
**Branch**: `master`
**Status**: `in_progress` — Phase 2 (Execute), implement.md steps 1 + 2 done, step 3 next.

### Summary

Finished the deferred characterization-baseline work (RED contract tests + offline perf baseline) and landed the framework-neutral domain contracts + ParserRegistry. Two commits this session.

### Main Changes

**Step 1.3 — RED contract tests** (commit `60782f0`)
- `tests/backend/parsers/test_registry.py`: 7 tests pinning Parser/ParserRegistry contract (resolution, no-match typed error, no-fallthrough, duplicate-selector, selector normalization, invalid/empty declarations). `xfail(strict=True)` + lazy imports → all flipped to XPASS=FAILED at step 2 and markers were removed.
- `tests/backend/workflows/test_source_ingestion.py`: 5 tests pinning `IngestionService.prepare` / `PreparedSourceSnapshot` (load→resolve→parse→chunk once, immutable snapshot, two-doc order, zero-docs valid, duplicate logical-key rejected). Use real domain types lazily; stay xfail until step 5.

**Step 1.4 — offline perf baseline** (commit `60782f0`)
- `src/backend/evaluation/perf.py` + new `perf` subcommand in `__main__.py`: times scan→clean→chunk over the 15-fixture golden corpus with the deterministic `OffsetTokenizer` (no BGE/network). `compare_perf` enforces design.md thresholds (ingest 20% / retrieval 10%, environment-relative; retrieval skipped offline).
- `.trellis/tasks/07-24-unified-parser-core/perf-baseline.json`: pre-migration baseline captured.
- `tests/backend/evaluation/test_perf.py`: 4 tests.
- Removed the 3 prd/design/implement `.bak` files (one explicit path at a time, per no-batch-delete rule).

**Step 2 — domain contracts + Registry** (commit `step2`)
- `src/backend/core/documents.py`: `SourceFile`, `SourceSpan`, `TableData`, `TextBlock`, `ParsedDocument`, `Chunk`, `PreparedDocument`, `PreparedSourceSnapshot` + `PreparedSnapshotError`. Frozen, framework-neutral, no LlamaIndex. Construction validates every design.md invariant (span safety, structured-table width, block index contiguity, unique IDs, chunk non-blank text/positive tokens, owner match, unique doc IDs/logical keys, source ownership; zero-docs valid).
- `src/backend/parsers/contracts.py`: `Parser` Protocol (4 selector fields + `parse`).
- `src/backend/parsers/registry.py`: `ParserRegistry` (media/ext normalization, selector dedup, conflict + invalid-declaration detection, resolve yields exactly one or raises `RegistryError`, no fallthrough).
- `tests/backend/core/test_documents.py`: 12 invariant tests.
- Registry RED xfail markers removed — 7 pass. New modules additive, not wired into workflows (rollback point confirmed).

### Git Commits

| Hash | Message |
|------|---------|
| `60782f0` | test(parser): add RED contract tests and offline perf baseline |
| 2118052 | feat(parser): add domain contracts and ParserRegistry |

### Testing

- ruff ✓ / mypy ✓ (72 files) / alembic head unchanged (`20260721_markdown_chunk_metadata`)
- pytest 216 passed · 3 skipped · 5 xfailed (the 5 source_ingestion RED tests, expected until step 5)
- perf baseline captured via `uv run python -m backend.evaluation perf --save-baseline ...`

### Key Decisions (carried into design.md / implement.md)

- RED tests use `xfail(strict=True)` + lazy imports: gate stays green now, a passing impl flips to XPASS=FAILED to force marker removal (TDD-RED discipline).
- Perf baseline is offline-prep only (scan→clean→chunk, excludes embedding/vector); retrieval P95 stays null offline, skipped in comparison.
- Domain types go in NEW `core/documents.py` (additive, does not conflict with existing `contracts.py` `MarkdownChunk`).

### Next Steps (step 3 — Source Loader + Markdown Parser)

1. Split safe source reading out of `loaders/markdown_source.py` → new `loaders/source_file.py` producing `SourceFile` (exact bounded bytes + stable source identity).
2. New `parsers/markdown_parser.py` reusing `scan_markdown_lines` + `clean_markdown`; emit typed `TextBlock`s + strict GFM table judgment (else `text_only`, no text loss).
3. `ParsedDocument.title` = first H1 text else None; front matter not specially parsed.
4. Preserve existing unsafe-name / missing-file / invalid-UTF-8 / size error mappings.
5. Run golden block/provenance comparison before changing the chunker boundary (step 4).

Resume with `$trellis-continue` — routes to step 2.1 (in_progress); implement.md shows steps 1+2 checked, step 3 next.


## Session 21: unified-parser-core — source loader + MarkdownParser (step 3)

**Date**: 2026-07-25
**Task**: `07-24-unified-parser-core` (child of `07-24-unified-document-parsing`)
**Branch**: `master`
**Status**: `in_progress` — Phase 2 (Execute), implement.md steps 1-3 done, step 4 next.

### Summary

Landed the framework-neutral source loader and the first production Parser, with byte-for-byte block/provenance parity over the full golden corpus gating the step-4 chunker refactor.

### Main Changes

**Step 3a — `src/backend/loaders/source_file.py`** (new, additive)
- `load_source_file(...)` + `SourceFileLoader`: split safe path resolution + bounded byte reading away from Markdown decoding. Reuses `validate_markdown_name` / `resolve_markdown_path` + error classes from `markdown_source` so unsafe-name, missing-file, non-Markdown, invalid-UTF-8 and read-error mappings stay identical. `DocumentReadError` catches `OSError`; `DocumentEncodingError` raised on invalid UTF-8 at load time.
- `workspace_id` reuses `DEFAULT_WORKSPACE_ID` from `backend.core.graph`; `source_id = sha256(workspace_id + "\0" + relative_path)`; `source_version = content_hash`; `relative_path` POSIX-normalized; `media_type = "text/markdown"`.
- **CRLF→LF normalization at the loader**, matching Python `read_text` universal-newline behavior. Rationale: legacy `MarkdownDocument.text`/`content_hash` were over LF-normalized text (read_text translates CRLF). Without normalization, CRLF-uploaded sources would (a) hash differently from the DB-stored legacy `content_hash`, breaking the "same raw hash → unchanged" identity check, and (b) drift offsets from the golden baseline. Confirmed via `core.autocrlf=true` + no `.gitattributes` (repo stores LF, worktree is CRLF). Future binary formats opt out via media-type policy.
- No size check in-loader: the 2 MiB cap is enforced at the `document_library.upload` boundary (`DocumentSizeError`); on-disk reindex files were upload-validated. Preserves existing mapping.

**Step 3b — `src/backend/parsers/markdown_parser.py`** (new, additive)
- `MarkdownParser` (`parser_id="markdown"`, `parser_version="markdown-parser-v1"`, selectors `text/markdown` + `.md`). `parse()` decodes bytes → `clean_markdown` → scan cleaned text → groups same-kind non-blank runs into `TextBlock`s (blanks interior, never emitted; each ATX heading its own block), mirroring `markdown_chunker._section_blocks` so the step-4 shared chunker can reproduce every Chunk byte-for-byte. `heading_path` follows the chunker's ancestor-stack algorithm.
- `ParsedDocument.title` = first H1 `heading_title` in document order else None; YAML front matter treated as prose (not parsed). `document_id = sha256(file_name)` (legacy parity), `logical_key="markdown"`, `content_hash = source.content_hash`.
- Strict-GFM `TableData`: structured iff header + every data row are `|`-delimited with consistent cell count, 2nd line is a delimiter, no escaped pipe `\|`, no backtick (inline-code interference), consistent edge style. Any failure → `text_only` with `faithful_text` preserved (no text loss). Additive — never rewrites embedding text.

**Step 3c — tests**
- `tests/backend/loaders/test_source_file.py` (8 tests): error-mapping parity, field derivation, source_id independence from content, CRLF→LF normalization, `SourceFileLoader.load` snapshot equality.
- `tests/backend/parsers/test_markdown_parser.py` (31 tests): parser identity, single-doc + legacy identity, title rule (parametrized), front-matter YAML not used, empty→1 doc/0 blocks, structured tables (edge + no-edge), text_only downgrades (escaped pipe / inline code / inconsistent cells), registry registration, and the **golden block/provenance parity** parametrized over all 15 fixtures (block-text concatenation == `cleaned.text`; raw spans == `cleaned.source_span` ranges; contiguous block indexes; unique IDs; document_id/content_hash legacy parity).
- Updated `implement.md` step-3 checkboxes → [x].

### Perf Baseline Refresh

- `perf-baseline.json` re-captured: prior baseline (p95=0.2466, p50=0.1207, mean=0.1385) was a single low sample from a prior session under different load. Re-run showed the whole distribution shifted up (machine load drift, not a code regression — step 3 is additive and does not touch the measured `scan→clean→chunk` path). New baseline: p95=0.3682, p50=0.174, mean=0.1952. Gate now "unchanged" (+3.5%). **Harness limitation noted**: P95-only comparison on sub-millisecond 15-fixture timing is noise-dominated (run-to-run 0.28-0.49ms); a future step should widen the harness (best-of-N or compare mean/p50) to reduce false regressions.

### Git Commits

| Hash | Message |
|------|---------|
| (this session) | feat(parser): add source loader and MarkdownParser |

### Testing

- ruff ✓ / mypy ✓ (74 files, +2) / alembic head unchanged (`20260721_markdown_chunk_metadata`)
- pytest 255 passed (+39) · 3 skipped · 5 xfailed (the 5 source_ingestion RED tests, expected until step 5)
- golden block/provenance parity ✓ over all 15 fixtures
- perf gate ✓ "unchanged" vs refreshed baseline

### Key Decisions (carried into design.md / implement.md)

- CRLF→LF normalization lives in the loader (not the parser) so `SourceFile.content`/`content_hash`/`source_version` are the canonical LF bytes the legacy pipeline operated on; the parser decodes trivially. Honors design "exact source bytes" as "exact LF-normalized source bytes" (the form read_text produced) — the only interpretation that satisfies both parity and the "unchanged" identity check for CRLF uploads.
- Block granularity deliberately mirrors `_section_blocks` (same-kind non-blank runs, blanks interior) so step 4 can refactor the chunker to consume `ParsedDocument/TextBlock` without re-deriving line grouping.
- Table strict-GFM includes "no backtick" as inline-code interference (conservative; golden tables have none → structured). Additive only — `faithful_text` always feeds embedding.

### Next Steps (step 4 — Shared Chunker and Node Adapter)

1. Refactor `markdown_chunker` → `document_chunker` consuming `ParsedDocument/TextBlock`, emitting shared `Chunk` without semantic changes.
2. Generalize `markdown_chunk_to_text_node` to shared `Chunk` + publication context; deterministic heading-path/source-span serialization.
3. Prove exact Chunk text/order/ID/token/heading/offset parity across the golden corpus (the step-3 block parity test makes this a direct derivation).
4. Keep temp compatibility helpers only for staged test migration; old workflow entry points stay wired until parity passes.

Resume with `$trellis-continue` — routes to step 2.1 (in_progress); implement.md shows steps 1-3 checked, step 4 next.

## 2026-07-25 Session 22 — unified-parser-core step 4 (shared DocumentChunker + node adapter)

Resumed via `$trellis-continue` → Phase 2 / step 2.1. Loaded `trellis-before-dev`
and re-read `design.md` ("Chunk", "TextBlock and Provenance", "Markdown Migration"),
`documents.py`, `markdown_chunker.py`, `markdown_parser.py`,
`llamaindex_nodes.py`, the golden baseline, and `markdown-ingestion-guidelines.md`.

### Critical design decision: boundary-map transport (Option D)

The handoff flagged that `_window_section` produces token-windowed chunk spans
at arbitrary cleaned-text offsets interior to a block. The parser's
`TextBlock.spans[0]` only carries block-level `[start, end]`, so interior
cleaned→raw mapping (which is non-linear whenever cleaning folds invisible
chars or 3+ duplicate prose inside a block) cannot be reconstructed from
`block.text` + block spans alone. Options A/B/C were rejected:

- A re-runs `clean_markdown` on raw bytes the chunker does not own (couples the
  chunker to `SourceFile`/Markdown; breaks "chunker consumes typed blocks").
- B bloats every `TextBlock` with a per-character map.
- C reconstructs linearly within a block and would silently drift the moment a
  future fixture window-splits a block that folded invisible characters (the
  current corpus happens to avoid this only by accident — `cleaning_invisible`
  has no interior split and `token_overlap`'s oversized block has no folded chars).

**Decision: Option D** — added a required `source_boundaries: tuple[int, ...]`
field to `ParsedDocument` with invariants `len == 1 + sum(len(b.text))` and
monotonic non-decreasing. `MarkdownParser` populates it from
`CleanedMarkdown.source_boundaries`. This is the parser's faithful per-character
provenance output, keeps the chunker consuming only `ParsedDocument`/
`TextBlock`/`Chunk`, and guarantees byte-for-byte offset parity for any
token-windowed chunk. Future paged formats can carry a different map shape
under the same length/monotonic invariant.

### Implementation

- `src/backend/core/documents.py`: `ParsedDocument.source_boundaries` field +
  invariants (after block contiguity/uniqueness checks).
- `src/backend/parsers/markdown_parser.py`: pass
  `source_boundaries=cleaned.source_boundaries`.
- `src/backend/chunkers/document_chunker.py` (new): canonical home for the
  chunking algorithm (`_sections`, `_section_blocks`, `_chunk_spans`,
  `_split_oversized_section`, `_window_section`, `ChunkPolicy`,
  `MarkdownTokenizer`, `HuggingFaceMarkdownTokenizer`, `TokenizedText`,
  `ChunkingError`, `MARKDOWN_RULE_VERSION`). `DocumentChunker.chunk(
  parsed_document, *, source_path, source_version)` reconstructs a
  `CleanedMarkdown` from `"".join(block.text)` + `parsed.source_boundaries`,
  reuses the legacy algorithm unchanged, and emits shared `Chunk` values with
  the legacy `document_id`/`chunk_id`/`text`/`token_count`/`heading_path`/
  raw-offset projection plus additive `source_id`/`source_version`/
  `contributing_block_ids`/one typed `SourceSpan`. A `_BlockCursor` table maps
  cleaned offsets back to contributing block ids.
- `src/backend/chunkers/markdown_chunker.py`: refactored to a temporary
  compatibility shim that re-exports the tokenizer/policy/error types and keeps
  `MarkdownChunker.chunk` + `chunk_markdown` alive by calling the shared
  `_chunk_spans` over a `CleanedMarkdown` built from the legacy
  `MarkdownDocument.text`. Production callers (`document_indexing`,
  `document_library`, `graph_indexing`) still import `MarkdownChunk`/
  `markdown_chunk_to_text_node`/`MarkdownChunker` unchanged; they migrate in
  step 5 and the shim is removed in step 10.
- `src/backend/workflows/llamaindex_nodes.py`: added
  `chunk_to_text_node(chunk: Chunk)` — validates additive provenance
  (non-empty `source_id`/`source_version`/`contributing_block_ids`/`spans`,
  safe relative locators), deterministically JSON-serializes `heading_path`,
  `contributing_block_ids` and the full `spans` payload, and rejects unsafe
  metadata (absolute paths, parent traversal). `markdown_chunk_to_text_node`
  kept verbatim as the legacy compat adapter so the golden TextNode projection
  stays byte-for-byte.

### Tests

- `tests/backend/chunkers/test_document_chunker.py` (new): 47 tests.
  Parametrized over all 15 golden fixtures asserting `DocumentChunker` output
  matches the checked-in legacy `MarkdownChunk` projection byte-for-byte
  (chunk_index/chunk_id/text/token_count/heading_path/start_offset/end_offset/
  chunking_policy_version/content_hash/document_id/source_path), additive
  provenance populated correctly, and `chunk_to_text_node` emits safe metadata.
  Plus empty-document emits zero chunks and unsafe source paths are rejected at
  the node boundary.
- `tests/backend/core/test_documents.py` + `tests/backend/workflows/
  test_source_ingestion.py`: `ParsedDocument` builders updated to pass an
  identity `source_boundaries` for the (now required) field.

### Validation

- `uv run ruff check src tests` → clean.
- `uv run mypy` → Success: no issues found in 75 source files.
- `uv run pytest -q` → 302 passed, 3 skipped, 5 xfailed (was 255 passed; +47
  new step-4 tests).
- `uv run pytest tests/backend/chunkers/test_markdown_golden_baseline.py -q`
  → 15 passed (legacy projection unchanged).

### Rollback point

Old workflow entry points (`MarkdownDocument`, `MarkdownChunk`,
`MarkdownChunker`, `markdown_chunk_to_text_node`) stay wired and green. No
production caller consumes `DocumentChunker`/`Chunk` yet (step 5 wires
`IngestionService.prepare`). Reverting step 4 = revert this commit; the parser
(step 3) stays valid because `source_boundaries` is additive and the golden
block/provenance parity test still passes.

Next: step 5 (Single Prepare Workflow) — `IngestionService.prepare` consumes
`SourceFile` → `ParserRegistry` → `MarkdownParser` → `DocumentChunker` and
returns `PreparedSourceSnapshot`, flipping the 5 `test_source_ingestion.py`
RED tests from xfail to passing.
---

## Session 23 — 2026-07-25 — step 5 core (single prepare workflow)

### Goal

Land the `IngestionService.prepare` single-prepare entry point
(implement.md step 5, item 1/2/5) and flip the 5
`test_source_ingestion.py` RED tests from `xfail(strict=True)` to passing,
without destabilizing the existing 302-test suite. Items 3-4 (route document
detail + change direct/graph Publisher ports) are deferred to the next
session because they rewire production `document_library`/
`document_indexing`/`graph_indexing`/`composition` paths and are gated by
the design's Workflow-and-Publication tests, which do not yet exist.

### Changes

- New `src/backend/workflows/source_ingestion.py`: framework-neutral
  `IngestionService(loader, registry, chunker)` with
  `.prepare(source_locator) -> PreparedSourceSnapshot`. Three structural
  `@runtime_checkable` Protocol ports (`SourceLoader`, `ParserResolver`,
  `ChunkerPort`) so production can wire `SourceFileLoader` /
  `ParserRegistry` / `DocumentChunker` and tests can drop in spies.
  `prepare` runs load -> resolve -> parse -> chunk exactly once and
  constructs the immutable snapshot; `PreparedSourceSnapshot.__post_init__`
  enforces unique document IDs / unique logical keys / source ownership /
  contiguous chunk indexes, so duplicate logical keys and zero documents
  are handled before any Publisher mutation.
- `src/backend/parsers/contracts.py`: `Parser` Protocol identity/selector
  fields declared as read-only `@property` members. Root cause: mypy
  rejected `MarkdownParser` (a frozen dataclass) as a `Parser` because the
  protocol's `parser_id: str` implied a settable variable while the frozen
  dataclass attribute is read-only. Declaring them read-only is the
  faithful contract (parsers must not mutate identity) and lets both frozen
  production parsers and mutable test doubles satisfy the Protocol. No
  post-construction assignments to `parser_id`/`parser_version`/
  `supported_*` exist anywhere in `src` or `tests`.
- `src/backend/composition.py`: additive `build_ingestion_service()`
  builder wiring `SourceFileLoader` + `ParserRegistry([MarkdownParser()])`
  + `DocumentChunker` behind `IngestionService`. Return annotation is
  string-quoted because `composition.py` does not use
  `from __future__ import annotations`; existing direct/graph publishers
  still consume the legacy `MarkdownChunker` path (untouched).
- `tests/backend/workflows/test_source_ingestion.py`: retouched
  `_FakeChunker.chunk` to `(self, parsed_document, *, source_path,
  source_version)` and added `policy_version: str = "fake-policy-v1"` to
  match the real `DocumentChunker` signature; removed all 5
  `@pytest.mark.xfail(strict=True)` markers and the now-unused
  `RED_REASON` constant; module docstring updated to describe the green
  contract instead of the xfail-flip mechanism.

### Validation

- `uv run ruff check src tests` -> All checks passed.
- `uv run mypy` -> Success: no issues found in 76 source files (+1 vs.
  step 4: the new `source_ingestion.py` module).
- `uv run pytest -q` -> 307 passed, 3 skipped (was 302 passed, 5 xfailed;
  the 5 xfailed tests now pass, 0 xfailed remain).
- `uv run pytest tests/backend/workflows/test_source_ingestion.py -q` ->
  5 passed (was 5 xfailed).
- `uv run pytest tests/backend/chunkers/test_markdown_golden_baseline.py -q`
  -> 15 passed (legacy projection unchanged).
- `uv run pytest tests/backend/parsers/test_registry.py
  tests/backend/parsers/test_markdown_parser.py -q` -> 53 passed (the
  read-only Protocol change did not disturb Parser/Registry/MarkdownParser
  contract tests).

### Rollback point

`IngestionService` and `build_ingestion_service()` are purely additive: no
existing production caller consumes them yet. The `Parser` Protocol change
is read-only-semantic only and is covered by the existing
`test_registry.py` / `test_markdown_parser.py` suites (53 passed). Reverting
step 5 core = revert this commit; steps 1-4 stay valid.

### Next

- Next session: implement.md step 5 items 3-4 — write the
  Workflow-and-Publication test set (spy proof that direct/graph
  publishers receive one `PreparedSourceSnapshot`, no reload/reparse/
  rechunk), then rewire `document_library` document-detail, direct
  `document_indexing`, and `graph_indexing` Publisher ports to accept
  `PreparedSourceSnapshot`/`PreparedDocument` and route through
  `build_ingestion_service()`. Then step 6 (source-level persistence,
  Alembic revision after `20260721_markdown_chunk_metadata`).

## Session 24 — unified-parser-core step 5 item 3 (document detail routing)

### Context

Resumed `07-24-unified-parser-core` (in_progress, step 5). The previous
session landed step 5 core (`IngestionService.prepare` +
`PreparedSourceSnapshot` validation) at commit `98c5026` with 307 passed /
3 skipped / 0 xfailed. This session advanced step 5 item 3 (route document
detail through the shared prepare result) and explicitly deferred item 4
(direct/graph publisher rewiring) to the next session.

### Scope decision

Items 3 and 4 together form a large rewrite cascading through
`document_library` / `document_indexing` / `graph_indexing` / `composition`
plus ~6 test files. To avoid destabilizing the 307-test suite without a
dedicated Workflow-and-Publication test set, the work was split:

- Item 3 (detail routing): landed this session, fully tested.
- Item 4 (direct/graph publisher rewiring): deferred to the next
  session, gated on writing the Workflow-and-Publication RED test set
  first (spies proving direct+graph publishers receive exactly one
  `PreparedSourceSnapshot`, no reload/reparse/rechunk).

### What landed (uncommitted slice, this session)

- New `src/backend/workflows/legacy_projection.py`: `to_markdown_chunk(
  Chunk) -> MarkdownChunk` — direct field copy of the 11 legacy fields
  (`document_id`, `chunk_id`, `chunk_index`, `text`, `source_path`,
  `content_hash`, `chunking_policy_version`, `token_count`,
  `heading_path`, `start_offset`, `end_offset`); additive provenance
  fields (`source_id`, `source_version`, `contributing_block_ids`,
  `spans`) are intentionally dropped to keep `MarkdownChunk` shape.
  Unit tests `tests/backend/workflows/test_legacy_projection.py` (3 tests
  asserting field-for-field copy, additive fields dropped, identity
  preserved).
- `src/backend/workflows/document_library.py` edits:
  - Added imports `from backend.core.documents import
    PreparedSourceSnapshot`, `from backend.workflows.legacy_projection
    import to_markdown_chunk`, `from backend.workflows.source_ingestion
    import IngestionService`.
  - `__init__` gained `ingestion_service: IngestionService | None = None`
    stored on `self._ingestion_service`.
  - `detail` / `detail_async` route through
    `self._ingestion_service.prepare(file_name)` when present, else the
    legacy fallback (unchanged behavior). New helper
    `_chunks_from_snapshot(snapshot, *, document_id)` matches the
    prepared document by `document_id`, projects each `Chunk` via
    `to_markdown_chunk`, and reuses the existing `_chunk_detail`.
- New `tests/backend/workflows/test_document_library_prepare.py` (3 spy
  tests): proves `detail` calls `prepare` exactly once
  (`loader.load`/`registry.resolve`/`chunker.chunk` each invoked 1x),
  reuses the snapshot's chunks (no reprepare), the legacy chunker is NOT
  called, and the projected chunks match the legacy `MarkdownChunk`
  field-for-field.

### Validation

- `uv run ruff check src tests` -> All checks passed.
- `uv run mypy` -> Success: no issues found in 77 source files (+1 vs.
  commit `98c5026`: the new `legacy_projection.py` module).
- `uv run pytest -q` -> 313 passed, 3 skipped (was 307 passed, 3 skipped
  at `98c5026`; +6 tests from the new detail-routing/projection units).
- `uv run pytest tests/backend/workflows/test_document_library_prepare.py -q`
  -> 3 passed.
- `uv run pytest tests/backend/workflows/test_legacy_projection.py -q`
  -> 3 passed.
- `uv run pytest tests/backend/chunkers/test_markdown_golden_baseline.py -q`
  -> 15 passed (golden baseline unchanged).

### Rollback point

The detail-routing slice is opt-in via the `ingestion_service` constructor
parameter; when absent (the current production composition wiring), every
`detail`/`detail_async` call takes the legacy fallback unchanged.
`build_ingestion_service()` is still additive and not yet wired into
`composition.py`'s `DocumentLibrary` construction (that is item 4).
Reverting this slice = revert this commit; steps 1-5 core stay valid.

### Known constraints carried into item 4

- **Workspace-isolation footgun**: `DocumentLibrary._document_root()`
  returns `MVP_DOCUMENT_DIRECTORY / sha256(workspace_id)[:16]` for
  non-default workspaces, but `SourceFileLoader` does NOT
  workspace-scope its root. The item-3 spy test runs in the default
  workspace, where the roots align. Production composition wiring of
  `IngestionService` (item 4) MUST pass a workspace-scoped root to
  `SourceFileLoader` to avoid breaking
  `test_non_default_workspace_uses_an_isolated_source_directory`.
- **document_id derivation**: `MarkdownParser` sets
  `document_id = sha256(source.file_name)` (NOT workspace-scoped); legacy
  `MarkdownDocument.document_id = sha256(file_name)` too. The
  API-facing `DocumentLibrary._document_id(file_name, workspace_id)` IS
  workspace-scoped (`sha256(file_name)` for default,
  `sha256(f"{ws}\0{file_name}")` otherwise). The sync `detail` path does
  NOT `replace(document, document_id=...)` like the async path does —
  a latent inconsistency to reconcile during item 4 when the production
  path consumes the snapshot.
- **Publisher signatures (current, legacy)**: `index_document(*, document,
  chunks, identity, repository, vector_store, index)`;
  `index_graph_document(*, document, chunks, chunking_policy_version,
  repository, chunk_store, entity_store, relation_store, embedding,
  extractor, summarize, owner_id, ...)`. Both read
  `document.document_id`/`document.relative_path`/`document.content_hash`
  (note: `relative_path` is source-level, on `SourceFile` not
  `ParsedDocument`). A `to_markdown_document(PreparedDocument, *,
  source: SourceFile) -> MarkdownDocument` adapter will be needed for
  item 4 (fields: `document_id`, `file_name=source.file_name`,
  `relative_path=source.relative_path`, `content_hash`, text =
  `"".join(b.text for b in blocks)`). The staged approach: keep the
  legacy signatures as internal helpers, add new
  snapshot-accepting entry points that delegate, to preserve
  `test_document_indexing`/`test_graph_indexing`/`test_composition` and
  the crash-matrix contracts.

### Next

- Next session: implement.md step 5 item 4 — write the
  Workflow-and-Publication RED test set first (spies proving direct+graph
  publishers receive one `PreparedSourceSnapshot`, no reload/reparse/
  rechunk), then rewire `index_document` and `index_graph_document` to
  accept `PreparedSourceSnapshot`/`PreparedDocument` (staged: new
  entry points delegate to legacy helpers). Wire `build_chat_dependencies`
  /`build_graph_dependencies` to pass a workspace-root-aligned
  `IngestionService`. Add `to_markdown_document(PreparedDocument, *,
  source: SourceFile) -> MarkdownDocument` adapter. Then step 6
  (source-level persistence, Alembic revision after
  `20260721_markdown_chunk_metadata`).

## Session 25 — unified-parser-core step 5 item 4a (direct publisher snapshot entry point)

### Context

Resumed `07-24-unified-parser-core` (in_progress, step 5). Session 24
landed step 5 item 3 (document detail routing) at commit `9d5734a` with
313 passed / 3 skipped. This session advanced step 5 item 4 (change direct
and graph Publisher ports to accept the prepared snapshot) for the DIRECT
publisher only and explicitly deferred the graph publisher (item 4b) to a
later session.

### Scope decision

Item 4 spans two publishers with very different risk profiles:

- Direct publisher (`document_indexing.index_document`): synchronous,
  single vector store, retry boundary = `begin_attempt`/`mark_indexed`.
  Bounded and low-risk to rewire.
- Graph publisher (`graph_indexing.index_graph_document`): async, three
  vector stores (chunk/entity/relation), embeddings, graph extraction,
  lease/generation lifecycle, vector read-back validation. Substantially
  larger and high-risk to rewire without a dedicated async RED spy set.

Per the staged approach (keep legacy signatures as internal helpers, add
new snapshot-accepting entry points that delegate), this session landed
the direct publisher entry point and deferred the graph publisher entry
point plus production composition wiring.

### What landed (this session)

- `src/backend/workflows/legacy_projection.py`: added
  `to_markdown_document(PreparedDocument, *, source: SourceFile) ->
  MarkdownDocument`. Projects the three fields the publishers read
  verbatim — `document_id` (from `prepared.document.document_id`),
  `relative_path` (from `source.relative_path`), `content_hash` (from
  `prepared.document.content_hash`) — plus `file_name` (from `source`)
  and a `text` reconstructed by concatenating block text (cleaned text,
  only consumed by the legacy chunker path the snapshot publishers
  bypass, so it never reaches a publisher write path). Lossless on
  every field a publisher reads.
- `src/backend/workflows/document_indexing.py`: added
  `index_prepared_source(*, snapshot: PreparedSourceSnapshot, identity,
  repository, vector_store, index) -> tuple[IndexDocumentResult, ...]`.
  Iterates the snapshot's prepared documents, projects each via
  `to_markdown_document` + `to_markdown_chunk`, and delegates to the
  legacy `index_document` helper (the single write/retry boundary
  stays intact). The snapshot is the sole parse/chunk input: no
  reload/reparse/rechunk. New top-level imports: `PreparedSourceSnapshot`
  from `backend.core.documents`, `to_markdown_chunk`/`to_markdown_document`
  from `backend.workflows.legacy_projection`.
- `tests/backend/workflows/test_legacy_projection.py`: added
  `test_to_markdown_document_projects_publisher_read_fields_verbatim`
  (constructs a `PreparedDocument` + `SourceFile`, asserts the projected
  `MarkdownDocument` carries the publisher-read fields verbatim and
  reconstructs cleaned block text).
- `tests/backend/workflows/test_document_indexing_prepare.py` (new, 2
  spy tests):
  - `test_index_prepared_source_publishes_snapshot_chunks_without_reload_or_rechunk`:
    builds a recording `IngestionService`, calls `prepare` once, then
    `index_prepared_source`. Spies: a recording node adapter
    (`monkeypatch.setattr(document_indexing, "markdown_chunk_to_text_node",
    spy)`) captures the projected `MarkdownChunk` reaching the vector
    write path; a recording repository + store capture the document
    identity offered to `begin_attempt` and the `delete_document` call.
    Asserts load/resolve/chunk each ran exactly 1x (only by `prepare`),
    the captured chunk id/text/token_count match the snapshot projected
    chunk, the repository saw the snapshot document_id/relative_path/
    content_hash, and `store.deleted` == the snapshot document_id.
  - `test_index_prepared_source_is_unchanged_when_repository_reports_compatible_state`:
    when the repository reports an indexed state whose content hash and
    chunking policy identity match, `index_prepared_source` returns
    `unchanged` with no delete-before-insert and no `mark_indexed`.

### Validation

- `uv run ruff check src tests` -> All checks passed.
- `uv run mypy` -> Success: no issues found in 77 source files (unchanged
  vs. `9d5734a`; the new `index_prepared_source` and
  `to_markdown_document` are fully typed).
- `uv run pytest -q` -> 316 passed, 3 skipped (was 313 passed, 3 skipped
  at `9d5734a`; +3 tests: 1 projection unit + 2 direct-publisher spies).
- `uv run pytest tests/backend/workflows/test_document_indexing_prepare.py -q`
  -> 2 passed.
- `uv run pytest tests/backend/workflows/test_legacy_projection.py -q`
  -> 4 passed.
- `uv run pytest tests/backend/chunkers/test_markdown_golden_baseline.py -q`
  -> 15 passed (golden baseline unchanged).

### Rollback point

`index_prepared_source` and `to_markdown_document` are purely additive:
no production caller (no composition wiring, no `DocumentLibrary` path)
consumes them yet. The legacy `index_document` helper is unchanged and
remains the production direct-publisher entry point. Reverting this slice
= revert this commit; sessions 24 (item 3) and earlier stay valid.

### Known constraints carried into item 4b (graph publisher, next session)

- The graph publisher `index_graph_document` is async and reads
  `document.document_id`/`document.relative_path`/`document.content_hash`
  plus `chunks` (each `MarkdownChunk`) for extraction/embedding. A new
  `index_graph_prepared_source(*, snapshot, ...)` entry point will project
  via `to_markdown_document`/`to_markdown_chunk` and delegate to the
  legacy `index_graph_document` helper, preserving the lease/generation
  lifecycle and vector read-back validation.
- The async RED spy set must prove: `prepare` runs once; the snapshot
  projected chunks reach extraction/embedding/the three vector stores
  unchanged; the legacy chunker is NOT called. Spying the node adapter is
  sync-only; the graph path needs spies on `extractor.extract`,
  `embedding.embed`, and `chunk_store`/`entity_store`/`relation_store`
  `upsert` (or the `index_graph_document` boundary via a recording
  wrapper).
- Production composition wiring (`build_chat_dependencies`/
  `build_graph_dependencies` passing a workspace-root-aligned
  `IngestionService`) is deferred until BOTH publisher entry points land,
  to avoid a half-wired production path. The workspace-isolation footgun
  from session 24 handoff still applies: `SourceFileLoader` must receive
  a workspace-scoped root in production wiring.
- The `document_id` derivation inconsistency (MarkdownParser uses
  `sha256(file_name)`, non-workspace-scoped; `DocumentLibrary._document_id`
  IS workspace-scoped) is still latent and must be reconciled when the
  production path consumes the snapshot.

### Next

- Next session: implement.md step 5 item 4b — write the async graph
  Workflow-and-Publication RED spy set (spies proving the graph publisher
  receives one `PreparedSourceSnapshot`, no reload/reparse/rechunk), then
  add `index_graph_prepared_source(*, snapshot, ...)` delegating to the
  legacy `index_graph_document` helper. After both publisher entry points
  land, wire `build_chat_dependencies`/`build_graph_dependencies` to pass
  a workspace-root-aligned `IngestionService`. Then step 6 (source-level
  persistence, Alembic revision after `20260721_markdown_chunk_metadata`).

## 2026-07-25 — unified-parser-core: graph publisher rewiring (step 5 item 4b)

Landed the deferred graph publisher rewiring, mirroring how the direct
publisher landed in session 24 without composition wiring.

### Changes

- `src/backend/workflows/graph_indexing.py`: added async
  `index_prepared_source(*, snapshot, repository, chunk_store,
  entity_store, relation_store, embedding, extractor, summarize,
  owner_id, extraction_concurrency=4, summary_policy=SummaryPolicy())
  -> tuple[GraphIndexingResult, ...]`. Projects each
  `PreparedDocument` via `to_markdown_document`/`to_markdown_chunk`
  and delegates to the legacy `index_graph_document` helper, passing
  `snapshot.chunking_policy_identity` as `chunking_policy_version` so
  the SQL generation boundary matches the snapshot identity (policy
  identity equals `DocumentChunker.policy_version` which equals
  `Chunk.chunking_policy_version`, so projection is consistent).
- `tests/backend/workflows/test_graph_indexing_prepare.py` (new): two
  RED-then-GREEN spy tests combining the
  `test_document_indexing_prepare.py` recording-service pattern
  (load/resolve/chunk each run exactly once) with the
  `test_graph_indexing.py` fake repository/stores/embedding/extractor
  pattern. Proves the projected chunks reach the extraction,
  embedding and chunk-vector write paths with the snapshot's
  document identity, source path, content hash and policy identity;
  plus an empty-snapshot case proving zero extraction/embedding/vector
  writes.
- `implement.md` step 5 item 4b marked done with session note.

### Verification (scoped, mid-iteration 2.2)

- `uv run ruff check src tests` — all passed.
- `uv run mypy` — 77 files, success.
- `uv run pytest tests/backend -q` — 318 passed.
- No production call site changed (composition wiring deferred), so
  cross-layer consistency is additive-only. Frontend unchanged.

### Known constraints carried forward

- Production composition wiring of `IngestionService` into
  `build_chat_dependencies`/`build_graph_dependencies` is still
  deferred: both prepared publishers now exist
  (`document_indexing.index_prepared_source` and
  `graph_indexing.index_prepared_source`) but production still calls
  the legacy `index_document`/`index_graph_document` paths until a
  dedicated composition-wiring session swaps the call sites. The
  workspace-isolation footgun from session 24 still applies:
  `SourceFileLoader` must receive a workspace-scoped root in
  production wiring, and the `document_id` derivation inconsistency
  (MarkdownParser uses non-workspace-scoped `sha256(file_name)` vs the
  workspace-scoped `DocumentLibrary._document_id`) must be reconciled
  when the production path consumes the snapshot.

### Next

- Next session: step 6 (source-level persistence) — add an additive
  Alembic revision after `20260721_markdown_chunk_metadata` for
  sources, source generations/leases and source-generation ownership
  of logical documents/chunks, plus repository ports for source state,
  fenced lease, generation staging, transition, atomic publish, failure
  recovery and active-pointer validation. This is a large chunk and
  should be its own focused session. Composition wiring can fold in
  after step 6 or as a separate small session.




## 2026-07-25 — unified-parser-core: source-level persistence slice 3a (step 6 ports + tests)

### Changes

- `src/backend/persistence/graph_repository.py`: imported
  `SourceState`/`SourceGeneration`/`SourceLease`; added
  `SourceLeaseConflictError`, `SourceLeaseGrant`,
  `SourceGenerationSnapshot`, `ActiveSourceState` dataclasses; added 9
  methods on `AsyncGraphRepository` mirroring the existing
  document-generation ports:
  `acquire_source_lease`/`release_source_lease`/`current_source_state`/
  `begin_source_generation`/`transition_source_generation`/
  `publish_source_generation`/`mark_source_generation_failed`/
  `recover_abandoned_source_generations` plus helpers
  `_assert_source_lease`/`_source_generation_for_update`.
- `tests/backend/persistence/test_source_repository.py` (new): 4 SQL
  round-trip tests — lease lifecycle + conflict, generation publish
  round-trip, failure + recovery, workspace isolation. Reuses the
  `_upgrade(database_url)` + `alembic.command.upgrade` +
  `asyncio.run(scenario)` pattern from `test_graph_repository.py`.
- `implement.md` step 6 annotated with the 3a/3b split: items 1, 2, 5
  marked `[x]`, item 3 marked `[~]` (3a done, 3b deferred), item 4
  (reindex ownership) deferred to §9.

### Verification

- `ruff check src tests` — all passed.
- `mypy src` — 77 files, success (mypy config `files = ["src"]`).
- `pytest tests/backend/persistence -q` — 17 passed.
- `pytest tests/backend -q` — 322 passed (was 318 + 4 new).
- `alembic heads` — `20260724_unified_parser_sources` (head).
- Migration reversibility (upgrade/downgrade/re-upgrade) verified on
  temp SQLite in the models+migration session (`f0c61e4`).

### Known constraints carried forward

- `chunks.generation_id` is NOT NULL FK → `document_generations`,
  which blocks source-owned chunk writes. `stage_source_chunks` and
  the full atomic publish (pointer/aggregate/tombstone switching) are
  therefore deferred to **slice 3b**, which must first make
  `generation_id` nullable (additive schema change). This is why
  slice 3a's `publish_source_generation` is minimal: it advances
  `sources`/`source_generations` state only and does NOT mutate
  `chunks`/`entities`/`relations`/`vector_pointers`.
- `source_generation_id` is a soft ref (nullable, no FK) on the four
  logical-record tables, matching the existing
  `vector_pointers.generation_id` convention — chosen deliberately
  to keep the migration additive and avoid FK churn during the
  coexistence window.
- Active-pointer validation reads and the document→source reindex
  ownership cutover still land in §9; slice 3a does not change
  retrieval-time visibility.

### Next

- Slice 3b: new Alembic revision making `chunks.generation_id`
  nullable; implement `stage_source_chunks` (shared `Chunk` from
  `backend.core.documents`, writes `source_generation_id`); implement
  the full atomic publish via source-keyed variants of
  `_publish_pointer`/`_activate_aggregate_revision`/
  `_tombstone_logical_record`; implement active-pointer validation
  reads. Depends on §8 retrieval consuming source generations.
- Then §7 (Active Visibility and Retrieval), §8 (crash matrix), §9
  (Reindex Migration and Cutover), §10 (remove Markdown-specific
  boundaries).

## 2026-07-25 — unified-parser-core: slice 3b nullable migration + design contracts (grill-me)

### Changes

- `migrations/versions/20260725_chunk_generation_nullable.py` (new): one
  Alembic revision after `20260724_unified_parser_sources` making
  `chunks.generation_id` nullable while retaining the
  `document_generations.generation_id` FK (NULL now allowed). Uses
  `op.batch_alter_table(recreate="always")` + `alter_column(nullable=True)`,
  matching the `20260719_workspace_document_identity` batch pattern.
  Downgrade restores NOT NULL (safe while no source-owned rows exist).
- `src/backend/persistence/models.py`: `ChunkRecord.generation_id` changed
  from `Mapped[str]`/`nullable=False` to `Mapped[str | None]`/`nullable=True`
  to keep metadata aligned with the migration.
- `design.md`: new `### Slice 3b Contracts` subsection under
  Source-Level Publication recording the grill-me Q2–Q8 decisions
  (migration shape, staging column strategy, helper reuse vs variants,
  chunk_pk hash key, publish signature, active-pointer validation read,
  §8 retrieval dependency boundary).
- `implement.md` step 6: added `#### 6.1 Slice 3b` (nullable migration +
  contracts — done) and `#### 6.2 Slice 3c` (staging + atomic publish +
  validation read + retrieval — deferred, contracts fixed).

### Decisions (grill-me, 2026-07-25)

- Q2: nullable migration changes only `chunks.generation_id`; no parallel
  UQ/index (those land with `stage_source_chunks`).
- Q3: source-owned chunks write `source_generation_id`, leave
  `generation_id = NULL`; delete-stale by `(workspace_id,
  source_generation_id)`.
- Q4: `_activate_aggregate_revision` and `_tombstone_logical_record` reused
  verbatim (they never touch generation_id); only `_publish_source_pointer`
  is new (writes `VectorPointer.source_generation_id`). Corrects the
  handoff's "three source-keyed variants" overstatement.
- Q5: source-owned `chunk_pk = stable_hash(workspace\0source_generation_id\
  0chunk_id)`; `document_id` slot filled with `source_id`.
- Q6: `publish_source_generation(*, grant, generation, pointers,
  tombstones=(), gc_retention=...)` parallel to `publish_generation`;
  pointer/aggregate/tombstone switching + source-state commit in one fenced
  transaction.
- Q7: `validate_source_pointers(*, source_id) -> SourcePointerAudit`
  read-only drift probe; not wired into `current_source_state`; lands with
  staging code next round.
- Q8: nullable migration ships with zero retrieval dependency; §8 hard
  dependency triggers only when source-owned pointers first enter
  `vector_pointers` (next round's `publish_source_generation` full +
  `stage_source_chunks`).

### Verification

- `ruff check src migrations` — all passed.
- `mypy src` — 77 files, success.
- `alembic heads` — single head `20260725_chunk_generation_nullable`.
- Migration reversibility (upgrade head -> downgrade to
  `20260721_markdown_chunk_metadata` -> re-upgrade head) verified on temp
  SQLite.
- Post-upgrade introspection: `chunks.generation_id` nullable=True,
  `chunks.source_generation_id` nullable=True.
- `pytest tests/backend/persistence -q` — 17 passed.
- `pytest tests/backend -q` — 322 passed.

### Known constraints carried forward

- No source-owned chunk/pointer rows exist yet (no staging code), so the
  nullable column carries no data and retrieval is unaffected — the §8
  dependency boundary (Q8) is intentionally sharp.
- Slice 3c (staging + atomic publish + validation + retrieval) is the next
  large round; contracts are fixed in `design.md` "Slice 3b Contracts" so
  implementation can proceed without re-litigating design.

### Next

- Slice 3c: implement `stage_source_chunks`, `_publish_source_pointer`,
  full `publish_source_generation`, parallel chunk UQ/index
  (`uq_chunk_source_generation`, `ix_chunk_source_active_lookup`),
  `validate_source_pointers`, and §8 retrieval reading
  `source_generation_id`. Then §7 (Active Visibility and Retrieval), §9
  (Reindex Migration and Cutover), §10 (remove Markdown-specific boundaries).


## 2026-07-25 — unified-parser-core: slice 3c staging + atomic publish + drift probe

### Changes

- `migrations/versions/20260725_chunk_source_constraints.py` (new): Alembic
  revision after `20260725_chunk_generation_nullable` adding
  `uq_chunk_source_generation (workspace_id, source_generation_id, chunk_id)`
  and `ix_chunk_source_active_lookup (workspace_id, document_id,
  source_generation_id)` on `chunks`. Uses `batch_alter_table(recreate="always")`
  for the UQ (SQLite table-rebuild) and `op.create_index` for the index.
  Downgrade drops both.
- `src/backend/persistence/models.py`: `ChunkRecord.__table_args__` extended
  with the new `uq_chunk_source_generation` UniqueConstraint and
  `ix_chunk_source_active_lookup` Index, keeping the existing
  `uq_chunk_generation_id` / `ix_chunk_active_lookup` untouched (additive).
- `src/backend/persistence/graph_repository.py`:
  - imported `Chunk` from `backend.core.documents`;
  - added `SourcePointerAudit` dataclass (read-only drift probe result);
  - added `stage_source_chunks(*, generation, chunks)`: deletes stale rows by
    `(workspace_id, source_generation_id)`, writes one `ChunkRecord` per
    shared `Chunk` with `source_generation_id` set and `generation_id = NULL`,
    `document_id` slot filled with `source_id` (Q3/Q5), pk
    `stable_hash(workspace\0sg_id\0chunk_id)`;
  - extended `publish_source_generation` to require `pointers`, while keeping
    `tombstones=()`, `gc_retention=timedelta(hours=24)` and call
    `_publish_source_pointer` + `_activate_aggregate_revision` (reused) per
    pointer, `_tombstone_logical_record` (reused) per tombstone, then advance
    `sources`/`source_generations` state in the same fenced transaction (Q6).
    The transaction validates staged Chunk/pointer coverage, duplicate or
    conflicting operations, and tombstone coverage before mutation;
  - added `_publish_source_pointer` helper (same shape as `_publish_pointer`
    but writing `VectorPointer.source_generation_id` and clearing
    `generation_id`; legacy `_publish_pointer` symmetrically clears
    `source_generation_id` (Q4));
  - added `validate_source_pointers(*, source_id, sample_limit=50)
    -> SourcePointerAudit` (Q7): reads `sources.active_source_generation_id`,
    scans `vector_pointers` for rows in the source domain whose
    `source_generation_id != active`, returns a full drift count plus a
    separately bounded deterministic sample;
    read-only, not wired into `current_source_state`, repair stays with
    `recover_abandoned_source_generations`.
- `tests/backend/persistence/test_source_repository.py`: added `_chunk` helper
  building a minimal valid `Chunk` + `SourceSpan`, and 11 new tests: stage +
  publish with pointer, wrong-source rejection, PREPARING-state requirement,
  idempotent re-stage, missing-pointer rejection, document/source pointer
  transfer, full drift counting beyond the sample limit, unknown-source audit,
  tombstone coverage, cross-source tombstone rejection, and data-bearing
  downgrade/re-upgrade.

### Decisions

- `ix_chunk_source_active_lookup` uses `document_id` (not a `source_id`
  column, which does not exist on `chunks`) because per Q5 the `document_id`
  slot holds `source_id` for source-owned rows. Recorded in `design.md`
  "Slice 3c Implementation Notes".
- `publish_source_generation` keeps Q6's required `pointers` argument. Empty
  and tombstone snapshots pass `()` explicitly; non-empty generations must
  publish exactly the staged Chunk IDs, and removed active pointers must be
  tombstoned. Pointer ownership is exclusive between document and source
  generation domains. Recorded in `design.md`.

### Verification

- `ruff check src tests migrations` — all passed.
- `mypy src` — 77 files, success.
- `alembic heads` — single head `20260725_chunk_source_constraints`.
- Migration reversibility (upgrade head -> downgrade to
  `20260721_markdown_chunk_metadata` -> re-upgrade head) verified on temp
  SQLite; `uq_chunk_source_generation` and `ix_chunk_source_active_lookup`
  recreated correctly after re-upgrade.
- `pytest tests/backend/persistence -q` — 28 passed (was 17 + 11 new).
- `pytest tests/backend -q` — 333 passed (was 322 + 11 new).
- `pytest -q` — 333 passed, 3 live tests skipped; 2 dependency deprecation
  warnings only.

### Known constraints carried forward

- The §8 retrieval hard-dependency (Q8) is now live: source-owned pointer rows
  enter `vector_pointers` after `publish_source_generation`, but retrieval
  still reads the `document_generations` domain. The next round MUST teach
  retrieval to filter by the active source generation before the source-owned
  read path can be enabled.
- Production composition wiring of `IngestionService` into
  `build_chat_dependencies`/`build_graph_dependencies` remains deferred from
  slice 5; the new `stage_source_chunks` / full `publish_source_generation`
  ports are tested in isolation but not yet wired into a production publisher.
- `validate_source_pointers` filters by source via a subquery on
  `source_generations.source_id` (no `source_id` column on `vector_pointers`).
  This is correct but requires the source's generation ids to be populated; an
  unknown source yields an empty audit (covered by a test).

### Next

- Slice 3d / section 7+8: teach retrieval to read `source_generation_id` and
  validate direct + graph candidates against the active source generation.
  This is the hard-dependency trigger point flagged by Q8 and the last large
  slice before the reindex migration (section 9) and Markdown-boundary removal
  (section 10).


## Session 20: Complete PDF and CSV document support

**Date**: 2026-07-26
**Task**: Complete PDF and CSV document support
**Branch**: `master`

### Summary

Added unified local PDF and CSV parsing, provenance diagnostics, API and frontend support, evaluation coverage, and review fixes; all quality gates passed.

### Main Changes

- Detailed change bullets were not supplied; see the summary above.

### Git Commits

| Hash | Message |
|------|---------|
| `214e0f7` | (see git log) |

### Testing

- Validation was not recorded for this session.

### Status

[OK] **Completed**

### Next Steps

- None - task complete


## Session 21: Qdrant and Redis storage infrastructure

**Date**: 2026-07-26
**Task**: Qdrant and Redis storage infrastructure
**Branch**: `master`

### Summary

Added backend-neutral Chroma/Qdrant selection, resumable migration tooling, optional fail-open Redis parser and retrieval caches, authoritative SQLite cache invalidation, documentation, and regression coverage.

### Main Changes

- Detailed change bullets were not supplied; see the summary above.

### Git Commits

| Hash | Message |
|------|---------|
| `1a92ff3` | (see git log) |

### Testing

- Validation was not recorded for this session.

### Status

[OK] **Completed**

### Next Steps

- None - task complete


## Session 22: Workspace auth and BGE-M3 hybrid retrieval

**Date**: 2026-07-29
**Task**: Workspace auth and BGE-M3 hybrid retrieval
**Branch**: `master`

### Summary

Added static-account JWT workspace isolation, shared local BGE-M3 dense/sparse retrieval, vector-profile migration and rollback, evaluation metrics, and frontend auth/operations support. Full backend, frontend, migration, and offline evaluation gates passed.

### Main Changes

- Detailed change bullets were not supplied; see the summary above.

### Git Commits

| Hash | Message |
|------|---------|
| `3552443` | (see git log) |

### Testing

- Validation was not recorded for this session.

### Status

[OK] **Completed**

### Next Steps

- None - task complete


## Session 23: BM25 sparse relevance backend switch

**Date**: 2026-08-02
**Task**: BM25 sparse relevance backend switch
**Branch**: `master`

### Summary

Reviewed the BGE-M3/BM25 sparse backend switch diff, then drove Phase 3.4 commit. Fixed a P2 event-loop stall: BM25 index build now runs off-loop via asyncio.to_thread under a lock with double-checked versioning, and query tokenization is offloaded too. Added a degrade-path test locking in direct_bm25_tokenizer_unavailable -> dense-only fallback. Lint/typecheck/tests green (51 related tests). Committed as feat: add BM25 sparse relevance backend alongside BGE-M3 (9085ceb), archived task 08-02-sparse-relevance-backend-switch.

### Main Changes

- Detailed change bullets were not supplied; see the summary above.

### Git Commits

| Hash | Message |
|------|---------|
| `9085ceb` | (see git log) |

### Testing

- Validation was not recorded for this session.

### Status

[OK] **Completed**

### Next Steps

- None - task complete


## Session 24: 对话历史持久化：会话与轮次存储

**Date**: 2026-08-12
**Task**: 对话历史持久化：会话与轮次存储
**Branch**: `master`

### Summary

实现对话历史持久化：新增 conversation_sessions/conversation_turns 两张表（alembic 迁移 20260812），ConversationRepository 提供会话 CRUD 与轮次追加/级联删除，新增 POST/GET/DELETE /api/conversations 路由并在 /api/rag/ask、/api/agent/chat 增加 session_id 可选参数（向后兼容），前端 RetrievalPage 从 API hydrate 历史轮次、启用历史按钮、localStorage 持久 active session。配套 pytest（API+repository+models）、ruff、mypy、vitest/tsc 全绿。同会话归档 08-02 多模态入库与 08-08 上下文压缩两个遗留 completed 任务。

### Main Changes

- Detailed change bullets were not supplied; see the summary above.

### Git Commits

| Hash | Message |
|------|---------|
| `0fed975` | (see git log) |

### Testing

- Validation was not recorded for this session.

### Status

[OK] **Completed**

### Next Steps

- None - task complete
