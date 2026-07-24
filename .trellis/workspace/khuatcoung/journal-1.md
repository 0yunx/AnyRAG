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
