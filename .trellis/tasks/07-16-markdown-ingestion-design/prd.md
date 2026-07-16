# Define Markdown Ingestion Pipeline

## Goal

Create an interface-first design document for the Markdown-only MVP ingestion
pipeline, from the fixed `data/documents/` directory to the minimal `MarkdownChunk`
contract consumed by the LlamaIndex RAG workflow.

## Confirmed Facts

- The MVP accepts Markdown files only and stores source documents by local path.
- The MVP pipeline is project-owned and deliberately minimal: source path →
  Markdown text read → chunker → `MarkdownChunk`.
- LlamaIndex receives completed `MarkdownChunk` values as `TextNode` inputs;
  it does not parse, clean, extract structure from, or split Markdown in this
  project.
- `CleanChunk` is a future enhancement contract for cleaning/normalization and
  structured extraction; it is not part of the MVP.
- The MVP chunker uses Markdown headings as preferred cut points. A heading
  section exceeding the configured token limit is cut into token windows with
  overlap. Headings are not extracted into structured metadata in the MVP; the
  original Markdown text is preserved in each chunk.
- The MVP chunker defaults to a maximum of 800 tokens with 100 tokens of
  overlap. These values must be explicit configuration defaults, not hidden
  literals in a chunking function.
- The MVP uses one fixed project-local document directory; it is not configured
  through `.env`. Directory recursion, arbitrary source paths, object storage,
  and database-backed source adapters are future enhancements.
- The ingestion entry point resolves a requested document name beneath that
  fixed directory and accepts Markdown files only.
- The fixed MVP document directory is `data/documents/`. The API accepts one
  relative filename, and rejects absolute paths, traversal segments, directories,
  missing files, and non-Markdown extensions.
- `POST /documents/index` performs synchronous ingestion and returns the result
  directly. The MVP has no background jobs, queue, Redis dependency, or polling
  endpoint.
- Re-indexing is idempotent: an unchanged `content_hash` returns `unchanged`
  without vector writes. A changed document deletes chunks by `document_id`
  before synchronously writing the new chunks. A write failure is retryable and
  does not retain an old-version rollback path in the MVP.
- `document_id` is the SHA-256 of the source path relative to the fixed MVP
  document directory. `content_hash` is the SHA-256 of the raw UTF-8 Markdown text.
  `chunk_id` is `{document_id}:{content_hash[:12]}:{chunk_index}`.
- LangExtract, PDF/HTML parsing, cloud object storage, Redis, RAG evaluation,
  and external observability are out of scope for this MVP.
- The output document belongs under `docs` and must define concrete Python
  interfaces, parameters, outputs, failures, and forbidden dependencies.

## Requirements

- Define the source-path validation and loader contract.
- Define the minimal Markdown text-read contract; do not introduce a parser
  abstraction in the MVP.
- Define the deliberately absent cleaning/extraction behavior and the upgrade
  boundary for a future `CleanChunk` stage.
- Define chunking inputs, outputs, stable IDs, provenance metadata, and
  re-index triggers.
- Define the handoff to the `MarkdownChunk` interface in the LlamaIndex design.
- Define API/error, logging, SQLite metadata, and pytest boundaries relevant to
  ingestion without implementing the pipeline.

## Acceptance Criteria

- [x] An interface-first Markdown ingestion design document exists under `docs`.
- [x] Every pipeline stage has typed input/output contracts and failures.
- [x] `MarkdownChunk` is compatible with the LlamaIndex design contract.
- [x] The document records the intentionally minimal chunking policy.
- [x] The document has no LangExtract/PDF/HTML or LlamaIndex parser dependency.
- [x] Tokenizer ownership, token/character offsets, and exact source-text fidelity are explicit.
- [x] Heading-first behavior covers preambles, consecutive/empty sections, packing, and oversized overlap.
- [x] Empty, whitespace-only, and heading-only documents have a defined zero-chunk result.
- [x] Changed indexing defines delete/write/SQLite ordering and retryable failure state.
- [x] Typed ingestion failures map to stable HTTP statuses and error codes.

## Open Questions

No blocking open questions remain.
