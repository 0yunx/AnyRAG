# Markdown MVP Ingestion Guidelines

Read [the Markdown ingestion contract](../../../docs/markdown-ingestion-design.md)
before changing any MVP source-to-index path.

## Required interface boundaries

- Accept one relative `.md` filename under fixed `data/documents/`; never accept
  arbitrary paths. The local document library may enumerate direct `.md` files
  for its UI list, but must not recurse into directories.
- Read raw UTF-8 text, then perform heading-first chunking with explicit
  `800`-token maximum and `100`-token overlap defaults.
- Emit `MarkdownChunk`, not `CleanChunk`. Do not clean, extract, normalize,
  summarize, or parse structure into metadata.
- Map only through `markdown_chunk_to_text_node` before LlamaIndex indexing.
- Use path-derived `document_id`, raw-content `content_hash`, and versioned
  `chunk_id` exactly as specified in the design contract.

## Re-indexing and failures

Same content returns `unchanged` without vector writes. Changed content deletes
old chunks by `document_id` before writing the new chunks. The flow is
synchronous and retryable; it has no background job or rollback in the MVP.

## Forbidden dependencies

No LangExtract, PDF/HTML reader, LlamaIndex reader, `NodeParser`,
`IngestionPipeline`, directory recursion, object storage, Redis, or API router
file reads. Code must include concise comments that explain added interfaces or
refactored logic for version-by-version review.

Browser upload uses a raw UTF-8 body capped at 2 MiB and `X-File-Name` validated
by the same loader filename policy. Upload may atomically create one file;
delete resolves one registered document ID and calls `Path.unlink()` once.
Directory, wildcard, recursive, and batch deletion are forbidden.
