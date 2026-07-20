# Markdown Chunking And Cleaning Design

## Boundaries And Data Flow

```text
MarkdownDocument(raw text + raw hash)
  -> preprocess.clean_markdown
  -> CleanedMarkdown(text + cleaned-boundary-to-raw-boundary map)
  -> MarkdownChunker(block scan + heading sections + model token windows)
  -> MarkdownChunk(text + token/heading/raw-offset metadata + policy identity)
  -> synchronous TextNode/Chroma or async graph SQL/vector generation
```

The loader remains a raw UTF-8 source boundary. Cleaning is a pure `preprocess/` step and never opens files. The chunker owns block scanning, heading state, token windows, and postconditions. LlamaIndex, graph extraction, repositories, and API code consume completed chunks only.

## Cleaning Contract

`CleanedMarkdown` contains `text` and a boundary map of length `len(text) + 1`. Each cleaned character boundary maps monotonically to a half-open boundary in the raw `MarkdownDocument.text`.

The cleaner is line/fence aware. It may remove BOM/zero-width/control characters outside fenced/indented code, cap prose blank-line runs, and collapse the third and later exact adjacent duplicate prose paragraph. It preserves line content inside code, and classifies headings, lists, quotes, tables, HTML, fenced code, and indented code as structural so deduplication never touches them. Every transformation is emitted through one mapping builder; regex replacement without source mapping is forbidden.

Chunks store cleaned text for embedding and raw `start_offset`/`end_offset` for provenance. Offsets identify the raw span that produced the cleaned chunk; exact text equality with the raw slice is not required after cleaning, but the mapping must be deterministic and in bounds.

## Tokenizer And Policy Identity

Production uses `tokenizers.Tokenizer.from_file` with a configured local `BAAI/bge-m3` `tokenizer.json`. Composition validates that the file exists and that its configured model matches the embedding model. Startup never downloads tokenizer assets. Unit tests inject a deterministic offset-aware tokenizer.

`MarkdownTokenizer.encode(text)` returns ordered token IDs and offsets. The adapter excludes model special tokens and validates monotonic, in-range offsets. Token windows are mapped back to cleaned character spans and retokenized; the chunker shrinks a proposed end until the final substring satisfies `token_count <= max_tokens`.

`ChunkPolicy.identity(tokenizer_fingerprint)` is a deterministic digest of:

- an explicit cleaning-rule version;
- an explicit Markdown block/heading-rule version;
- tokenizer model ID and SHA-256 of `tokenizer.json`;
- max chunk tokens and overlap tokens.

Changing tokenizer bytes or numeric settings changes the identity automatically. A code change to cleaning/parser semantics must bump its owning rule version. `CollectionIdentity`, every `MarkdownChunk`, synchronous no-op checks, and graph generation all receive the same computed identity. Empty documents pass policy identity explicitly instead of deriving it from `chunks[0]` or an old fallback string.

## Markdown Structure And Chunking

One line scanner recognizes CommonMark-style backtick/tilde fences with matching close characters and lengths. Only ATX headings outside fences update heading state. A second stateful pass recognizes pipe tables from a valid delimiter row even without edge pipes and keeps lazy/indented list continuations attached across internal blanks. A level-N heading replaces level N and drops deeper entries; each section receives the resulting `heading_path` tuple.

Consecutive sections are greedily packed only when their combined exact cleaned span fits the token limit. No overlap is added during packing. A section over the limit is split using tokenizer boundaries with token overlap. Under-limit heading sections, tables, lists, and fenced blocks therefore stay intact; only an oversized section may be windowed.

Every emitted chunk satisfies:

- nonblank cleaned text;
- contiguous cleaned span and mapped raw half-open offsets;
- deterministic index and ID;
- exact real tokenizer count at or below the policy limit;
- heading path associated with the first section represented by the chunk.

## Contract And Persistence Changes

`MarkdownChunk` adds `token_count`, `heading_path`, `start_offset`, and `end_offset`. `markdown_chunk_to_text_node` validates and forwards them as Chroma-safe scalar metadata (heading path encoded deterministically). Async graph vectors carry the same fields.

The authoritative `chunks` table adds the four metadata fields through a new Alembic revision; `heading_path` is canonical JSON text. Repository writes persist the fields. Retrieval may continue projecting only the fields it currently needs, while document-detail API responses expose the new metadata for inspection and source navigation.

`DocumentLibrary` receives one injected `MarkdownChunker` and uses it for detail, sync index, async index, and reindex. Composition builds the tokenizer/chunker once, derives `CollectionIdentity` from its policy identity, and injects both. Tests inject a fake chunker/tokenizer and never need local model files.

## Compatibility, Rollout, And Failure

The new policy identity makes all previously indexed `markdown-heading-character-v1` documents incompatible. Direct collection names contain a safe digest of the policy identity, so a policy change opens a fresh collection instead of failing against old metadata. Startup reconciliation creates or reuses one `policy:<version>` reindex job containing only indexed graph documents whose stored policy differs; no mixed-policy writes are allowed within a document generation.

Missing/unreadable/invalid tokenizer files fail dependency construction with `RagConfigurationError`/`ChunkingError` before vector deletion. Chunk postcondition failures also occur before indexing mutation. The schema is upgraded with `alembic upgrade head`; application startup does not mutate it.

Rollback consists of reverting code/config and applying the new migration downgrade before reusing the old collection. Old vectors are not silently reused under a new policy.

## Key Tradeoffs

- Local tokenizer assets add a deployment prerequisite, but token counts match the embedding model and remain offline/deterministic.
- Raw offsets plus cleaned text require a boundary map, but preserve both embedding quality and source traceability.
- Conservative adjacent prose deduplication removes obvious copy noise without attempting semantic or global deduplication.
- Structure preservation is guaranteed for under-limit sections; an individually oversized structure must still be token-windowed to enforce the hard maximum.
