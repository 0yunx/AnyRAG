# PDF 与 CSV 格式扩展设计

## Status

已于 2026-07-26 经用户审核批准。前置任务 `07-24-unified-parser-core` 已完成生产切换与质量门，并归档至 `../archive/2026-07/07-24-unified-parser-core`。

## Scope

本设计在统一解析核心上增加两个文件 Parser：本地文本型 PDF 和 CSV。两者复用同一个来源加载、Parser Registry、准备、切块、TextNode、直接/图索引、来源代际发布、重建和删除流程，并接入现有 FastAPI 与 React 文档管理界面。

不在本任务实现 OCR、LlamaParse、图片资产持久化、PDF/CSV 预览、逐行 CSV 业务身份或数据库连接器。

## Architecture

```text
Browser (.md/.pdf/.csv)
          |
   DocumentLibrary upload policy
          |
   bounded SourceFileLoader
          |
      ParserRegistry
     /       |       \
Markdown   PyMuPDF    CSV stdlib
 Parser     Parser     Parser
     \       |       /
 ParsedDocument + TextBlock + ParseDiagnostic
          |
   shared DocumentChunker
          |
  PreparedSourceSnapshot
      /             \
 Direct Publisher   Graph Publisher
      \             /
 SourceGeneration + diagnostics atomic commit
          |
 active SQL pointers / retrieval visibility
          |
 API DTO + Zod + document UI
```

`IngestionService.prepare()` remains the only parse/validate/chunk entry. Parser implementations never access SQL, Chroma, LlamaIndex, Publishers or HTTP types.

## Dependency Gate

Implementation must not begin by copying the legacy Markdown path. Before enabling PDF/CSV, the core task must have completed:

- source-level publication coordination for direct and graph paths;
- active source-generation visibility in retrieval;
- source-owned reindex migration and cutover;
- removal of production `MarkdownDocument` / `MarkdownChunk` boundaries;
- full Trellis quality check.

If these conditions are not met, this task may add isolated Parser contract tests but must not wire a second production pipeline.

## Domain Contracts

### Source Policies

A format-neutral source policy owns the allowed extension, canonical media type and byte limit:

| Extension | Media type | Byte limit |
| --- | --- | ---: |
| `.md` | `text/markdown` | 2 MiB |
| `.pdf` | `application/pdf` | 50 MiB |
| `.csv` | `text/csv` | 20 MiB |

The API passes `X-File-Name`, declared `Content-Type` and raw bytes to the document workflow. The workflow validates the filename, derives the policy, verifies content, writes one sibling temporary file, and atomically replaces the final explicit path. It never accepts directories, wildcards, recursive operations or batch deletion.

PDF verification requires a PDF header and successful PyMuPDF open. CSV verification requires strict UTF-8/BOM decode plus dialect/header validation. A client-declared media type that conflicts with the verified extension/content is rejected; it never selects another Parser silently.

### Provenance and Offset Basis

`SourceSpan` gains:

- `row_number: int | None`, one-based when present;
- `offset_basis: Literal["raw_text", "parsed_text"]`.

Markdown keeps `raw_text` offsets and no page/row. PDF uses `parsed_text` offsets plus one-based `page_number`; CSV uses `parsed_text` offsets plus the physical one-based `row_number`. PDF byte offsets are never fabricated from extracted text.

`ParsedDocument.source_boundaries` remains a monotonic per-character boundary map. For PDF/CSV it maps reconstructed Block text to the parser's canonical text space. Chunk primary `start_offset` / `end_offset` remain available for API compatibility, while `Chunk.spans` is authoritative for page/row provenance.

### ParseDiagnostic

Add a framework-neutral immutable value:

```python
@dataclass(frozen=True)
class ParseDiagnostic:
    code: Literal["OCR_SKIPPED_PAGE", "EMPTY_PAGE_SKIPPED"]
    severity: Literal["warning"]
    relative_locator: str
    page_number: int | None = None
    row_number: int | None = None
```

Diagnostics use allowlisted codes and typed locations, never arbitrary messages or metadata. `ParsedDocument` carries ordered diagnostics; `PreparedSourceSnapshot` validates source ownership and deterministic order.

### Stable Identity

PDF and CSV each use one fixed logical key and therefore one `ParsedDocument` per source. `document_id` remains the stable digest of source identity plus logical key. Parser version, source bytes and canonical parser output participate in content/policy compatibility, but titles and diagnostics do not alter source/document identity.

## PDF Parser

### Engine and Licensing

Use PyMuPDF 1.28.x through its public `pymupdf` module. No PyMuPDF object crosses `parsers/pdf_parser.py`. The repository adds AGPL-3.0 `LICENSE` and a third-party notice identifying PyMuPDF and its license. A future closed-source/commercial deployment must revisit licensing.

### Open and Limits

Open the immutable in-memory source bytes using `pymupdf.open(stream=..., filetype="pdf")` in a context manager. Enforce:

- 50 MiB before open;
- 500 pages immediately after open;
- 20 MiB cumulative extracted UTF-8 text during parsing.

`document.needs_pass` produces `PDF_PASSWORD_REQUIRED`; malformed/open failures produce `INVALID_PDF`; limits produce `SOURCE_LIMIT_EXCEEDED`. Errors chain internal causes but expose no absolute path, raw metadata or content.

### Blocks and Reading Order

Each PDF maps to one document. A page yields zero or more ordered Blocks, all with the same one-based page number. Use PyMuPDF sorted text blocks as the base reading order. Normalize line endings only; do not apply Markdown cleaning or heading heuristics.

Detect tables before final prose projection. Table rectangles suppress overlapping prose extraction so table content is indexed once. Stable tables become `TextBlock(kind="table")` with structured `TableData`; ambiguous headers, missing cells, merged cells, cross-page continuation or non-rectangular output becomes `text_only`. Both states preserve one faithful text representation for Embedding.

Non-table text becomes `prose`. Empty structural Blocks are omitted. Blocks are assigned contiguous indexes after all page/table ordering is finalized.

### Titles

Read `/Title`, normalize whitespace, and accept it only when nonblank, free of control characters and at most 256 characters. Otherwise use the safe filename stem. Font size and layout never infer a title. The title is display/search metadata only.

### Scanned, Blank and Mixed PDFs

- If no page yields text and at least one page contains raster content, raise `OCR_REQUIRED` and publish nothing.
- If the document is truly blank (no text or raster content), raise `EMPTY_DOCUMENT` and publish nothing.
- In a mixed PDF, an image-only page records `OCR_SKIPPED_PAGE`; a truly blank page records `EMPTY_PAGE_SKIPPED`. Other text pages continue.
- Damage and password requirements never map to OCR errors.

No OCR engine, image extraction, image bytes or multimodal description is invoked.

## CSV Parser

### Decode and Dialect

Decode only UTF-8 or UTF-8 BOM. Use Python `csv` and limit delimiter candidates to comma, semicolon, Tab and pipe. Detection operates on a bounded sample, then the selected dialect is validated across the complete file. Ambiguous detection returns `CSV_DIALECT_AMBIGUOUS`.

The first non-skipped record is the header. Headers must be nonblank and unique after the same normalization used for validation. Every data row must match header width. Empty physical lines are skipped without renumbering later rows.

Enforce 100,000 data rows, 256 columns and 64 KiB per decoded cell before preparation completes. Invalid UTF-8, header, width, dialect and limit failures have distinct stable Parser/source codes.

### Document and Blocks

One CSV source maps to one document titled with the safe filename stem. Each data row maps to one `TextBlock(kind="table")`:

- `TableData.headers` preserves original column order;
- `TableData.rows` contains exactly the current row;
- `SourceSpan.row_number` is the physical one-based record start line reported by the parser;
- faithful/Embedding text is deterministic `header: value` lines in column order;
- empty values retain their header;
- embedded CR/LF inside a quoted cell uses an explicit deterministic escape in faithful text while the exact cell value remains in `TableData`.

No whole-file duplicate table Block is emitted. An empty data set with a valid header produces one valid zero-Block document; a missing header is an error.

## Shared Chunking and TextNode Mapping

`DocumentChunker` keeps the existing Markdown compatibility strategy, then uses one generic ordered-Block strategy for PDF and CSV:

- greedily pack complete Blocks under the tokenizer limit;
- never duplicate table/prose content;
- only token-window a single Block that exceeds the limit;
- preserve all contributing Block IDs and ordered SourceSpans;
- allow a Chunk to cover multiple pages or rows, with spans remaining authoritative;
- include parser/block strategy identity in chunk policy identity so semantic changes trigger rebuilds.

The LlamaIndex adapter maps exactly one completed `Chunk` to one `TextNode`. It serializes page/row spans and diagnostic-free provenance into Chroma-safe scalar strings. It does not parse PDF/CSV, detect tables or alter text.

## Diagnostics Persistence

Add an additive `source_generation_diagnostics` table keyed by `(workspace_id, source_generation_id, diagnostic_index)`. Store only allowlisted code/severity, safe relative locator, optional page/row and timestamps. Do not copy a mutable warning blob onto `sources`.

Diagnostics are staged with the source generation before vector mutation. `publish_source_generation` switches the active source generation and therefore active diagnostics in the same fenced SQL transaction as pointers/version. Failed, cancelled or stale generations never replace old active diagnostics. Tombstone generations expose no active diagnostics.

Repository reads diagnostics by joining through `sources.active_source_generation_id`. List projection returns `has_warnings`; detail returns ordered diagnostics.

## API and Frontend

### API

Keep the raw-body upload endpoint and `X-File-Name`. Accept only the three canonical media types. Additive DTO fields:

- `DocumentSummaryResponse.media_type`;
- `DocumentSummaryResponse.has_warnings`;
- `DocumentDetailResponse.diagnostics`;
- Chunk provenance with safe page/row span projections where available.

Known source/parser failures map to the standard safe envelope. Invalid type/content/encoding/dialect/password/OCR-required/empty/limits are 422; conflicts remain 409; unavailable persistence/parser infrastructure is 503. Existing Markdown response fields and delete 204 semantics remain unchanged.

### Frontend

The document input accepts `.md,.pdf,.csv` and uses a strict extension-to-content-type mapping. Labels become format-neutral. The list adds a compact file-type indicator and warning state. The detail dialog shows diagnostics before chunks, with page numbers for PDF warnings. It does not add PDF/CSV preview, new routes or client-side parsing.

All payloads are decoded in `api/schemas.ts`; TanStack Query remains the remote-state owner. Upload/index/delete invalidate only document queries.

## Error Matrix

| Condition | Stable code | HTTP |
| --- | --- | ---: |
| unsupported extension/media mismatch | `UNSUPPORTED_DOCUMENT_TYPE` / `DOCUMENT_MEDIA_MISMATCH` | 422 |
| PDF invalid/password/scanned/blank | `INVALID_PDF` / `PDF_PASSWORD_REQUIRED` / `OCR_REQUIRED` / `EMPTY_DOCUMENT` | 422 |
| CSV invalid encoding/dialect/header/width | dedicated `CSV_*` code | 422 |
| PDF/CSV resource limit | `SOURCE_LIMIT_EXCEEDED` | 422 |
| duplicate source | existing conflict code | 409 |
| SQL/vector/parser runtime unavailable | existing typed unavailable code | 503 |

Operational logs may include request ID, workspace-safe source ID, media type, parser ID/version, counts, duration and safe code. They must not include absolute paths, PDF metadata dictionaries, CSV rows/cells or document text.

## Migration and Rollback

1. Finish and validate the unified-parser core cutover.
2. Add `row_number` / offset-basis serialization support and the diagnostics table without dropping legacy columns or rows.
3. Add dependency/license files, Parsers and fixtures before production registration.
4. Register PDF/CSV only after their contract, shared Chunker and workflow tests pass.
5. Enable API/frontend formats after full source-generation crash tests pass.

Rollback disables PDF/CSV registration and upload acceptance while leaving additive diagnostics rows/table intact. Existing Markdown data and collections remain readable. Do not delete uploaded files or legacy data as part of rollback.

## Test Strategy

- Contract tests cover row/page provenance, offset basis, diagnostics, identity and Registry conflicts.
- Checked-in synthetic fixtures cover multi-page PDF text, images plus text, pure scan, blank, password, damage, structured/text-only/cross-page tables and title metadata.
- CSV fixtures cover BOM, all delimiters, quoted newlines, empty values/lines, ambiguous dialect, invalid headers/width/encoding and every limit boundary.
- Workflow spies prove each source is loaded, resolved, parsed and chunked once and both Publishers receive the same snapshot.
- Migration-backed crash tests prove diagnostics and PDF/CSV source versions switch atomically with active pointers.
- API/frontend tests cover three media types, mismatches, warnings, full document lifecycle, Zod decoding and responsive warning UI.
- Retrieval evaluation adds non-sensitive PDF/CSV cases with page/row source spans.
- Default tests are offline and never invoke OCR, LlamaParse or provider networks.

## Trade-Offs

- Combining PDF and CSV increases task breadth, but both formats share the same cross-layer cutover and jointly prove the extension contract.
- PyMuPDF provides layout/table/image coordinates for future work but commits the open-source project to AGPL-3.0 unless a commercial license is obtained.
- One CSV document avoids unstable row identities; individual row management is deferred.
- Persisted diagnostics add schema/API work but prevent partial mixed-PDF indexing from appearing silently complete.
- Conservative table fallback favors traceability over aggressive but incorrect structure.
