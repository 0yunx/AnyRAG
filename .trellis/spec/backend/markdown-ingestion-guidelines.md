# Markdown Ingestion Guidelines

Production ingestion now enters the format-neutral contracts in
[`unified-source-ingestion-guidelines.md`](./unified-source-ingestion-guidelines.md).
The Markdown rules below remain the compatibility baseline for scanning,
cleaning, chunk identity, and rollback-only legacy entry points; do not build a
second Markdown-specific publication workflow from their historical signatures.

Read [the Markdown ingestion contract](../../../docs/markdown-ingestion-design.md) before changing any source-to-index path.

## Scenario: Cleaned, model-tokenized Markdown chunks

### 1. Scope / Trigger

Use this contract for Markdown loading, line parsing, preprocessing, chunking, document detail responses, TextNode metadata, chunk persistence, or no-op/reindex identity checks. The only supported source remains one relative UTF-8 `.md` file beneath the workspace document root.

### 2. Signatures

```python
def scan_markdown_lines(text: str) -> tuple[MarkdownLine, ...]: ...
def clean_markdown(text: str) -> CleanedMarkdown: ...

class MarkdownTokenizer(Protocol):
    @property
    def model_id(self) -> str: ...
    @property
    def fingerprint(self) -> str: ...
    def encode(self, text: str) -> TokenizedText: ...

class MarkdownChunker:
    @property
    def policy_version(self) -> str: ...
    def chunk(self, document: MarkdownDocument) -> Sequence[MarkdownChunk]: ...
```

`MarkdownChunk` carries `token_count`, `heading_path`, raw `start_offset`/`end_offset`, and `chunking_policy_version`. The `chunks` table persists those fields; document-detail API chunks expose the same values.

### 3. Contracts

- Flow is loader → `parsers/markdown_blocks.py` → `preprocess/markdown_cleaner.py` → injected `MarkdownChunker` → LlamaIndex/graph indexing.
- Production chunking uses the locally preloaded `BAAI/bge-m3` `tokenizer.json`; startup never downloads it. Configuration keys are `EMBEDDING_TOKENIZER_PATH`, `CHUNK_MAX_TOKENS`, and `CHUNK_OVERLAP_TOKENS`.
- Cleaning removes narrow invisible/control noise, caps prose blank runs, and folds only runs of 3+ identical adjacent prose paragraphs to one. It never deduplicates non-adjacent content or structural Markdown/code.
- `CleanedMarkdown.source_boundaries` has `len(text)+1` monotonic raw character boundaries. Chunk offsets are half-open offsets into `MarkdownDocument.text`; chunk text is the corresponding cleaned span.
- ATX headings outside matching backtick/tilde fences update `heading_path`. Fenced pseudo-headings never split a section. A valid pipe-table delimiter retroactively classifies its adjacent header and following pipe rows, including tables without leading/trailing pipes. List markers retain lazy and indented continuation lines across internal blanks until a new top-level block.
- Greedily pack under-limit heading sections. In an oversized section, split first at Markdown block boundaries; token-window only a block that itself exceeds the maximum. Overlap is measured in tokenizer tokens and applies only to windows.
- Policy identity is a deterministic digest of cleaning/parser rule versions, tokenizer model and file SHA-256, max tokens, and overlap. Sync `CollectionIdentity`, graph generations, empty documents, and every chunk use that same identity. The direct Chroma collection name includes a safe digest of that identity. Startup queues one idempotent `policy:<version>` reindex job containing only indexed graph documents whose stored policy differs. Rule-version constants must be bumped with semantic rule changes.
- Browser upload remains a raw UTF-8 body capped at 2 MiB with `X-File-Name`; recursive, wildcard, and batch deletion remain forbidden.

### 4. Validation & Error Matrix

| Condition | Required result |
| --- | --- |
| unsafe/non-Markdown path or invalid UTF-8 | existing typed loader error before parsing |
| missing/unreadable/invalid local tokenizer | `RagConfigurationError` or chained `ChunkingError` before vector mutation |
| invalid token limits or tokenizer offsets | `ChunkingError` |
| nonblank text produces no tokens, non-advancing window, or final count exceeds max | `ChunkingError` |
| same raw hash and complete policy/collection identity | `unchanged`, no vector write |
| same raw hash but tokenizer/rule/limit/policy differs | use a new direct collection identity and rebuild; never return `unchanged` |
| startup sees indexed graph documents with an old/null policy | reuse or create one active policy-scoped reindex job for exactly those documents |
| empty cleaned document | valid zero-chunk index using the explicit current policy identity |

### 5. Good / Base / Bad Cases

- Good: a fenced code block containing `# fake` remains intact and inherits the preceding real heading path; raw offsets locate the original fenced span.
- Base: several small heading sections pack into one chunk with no overlap and a real token count below the limit.
- Bad: default to character counts, download a tokenizer during startup, strip code/table/list whitespace, derive empty-document policy from `chunks[0]`, or reuse a v1 collection under a v2 policy.

### 6. Tests Required

- Cleaner unit tests assert invisible removal, blank-run capping, 3+ adjacent prose folding, protected code/table/list content, and complete raw-boundary maps.
- Chunker unit tests assert local tokenizer loading, real-token ceilings, fenced heading handling, heading paths, edge-pipe-free tables, multiline list continuations, structural block preservation, token overlap, deterministic IDs/metadata, and invalid-offset rejection.
- Workflow tests assert policy-derived direct collection names, policy-change reindex for sync, explicit policy propagation for empty graph generations, startup mismatch selection, and active policy-job reuse.
- Repository/migration tests assert `token_count`, JSON `heading_path`, and raw offsets survive SQL round trips.
- API/frontend decoder tests assert all chunk metadata fields cross the HTTP boundary without local recasting. Default tests never access model/provider networks.

### 7. Wrong vs Correct

```python
# Wrong: character windows lose model limits, Markdown structure, and raw provenance.
text[start : start + max_tokens]

# Correct: inject the composition-owned model chunker and carry one policy identity.
chunks = chunker.chunk(document)
await graph_indexer(document, chunks, False, chunker.policy_version)
```

## Forbidden Dependencies

No LangExtract, PDF/HTML reader, LlamaIndex reader, `NodeParser`, `IngestionPipeline`, directory recursion, semantic/LLM cleaning, object storage, Redis, or API router file reads.
