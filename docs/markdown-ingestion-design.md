# AnyRAG Markdown Ingestion Interface Contract

**Status:** MVP implementation contract  
**Input:** one Markdown filename under `data/documents/`  
**Output:** `MarkdownChunk[]` for the LlamaIndex RAG workflow  
**Consumer contract:** [LlamaIndex RAG design](./llamaindex-rag-design.md)

## 0. Fixed MVP flow

```text
POST /documents/index {file_name}
  → resolve fixed directory path
  → read UTF-8 Markdown text
  → fence-aware line parser
  → conservative cleanup with raw offset mapping
  → BGE-M3 tokenizer / heading-and-block-first chunker
  → MarkdownChunk[]
  → LlamaIndex TextNode[]
  → ChromaDB + SQLite metadata
```

No semantic/LLM cleaning, directory scan, batch import, background job,
LangExtract, PDF/HTML reader, object storage, or rollback is part of this
contract.

## 1. Constants and shared types

**Owner:** `loaders/`, `chunkers/`, and `workflows/` share these value types.

```python
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol, Sequence

# Added for the MVP: fixed source location; this is intentionally not .env config.
MVP_DOCUMENT_DIRECTORY = Path("data/documents")

# Added for predictable RAG context size; callers may not hide alternate literals.
DEFAULT_MAX_CHUNK_TOKENS = 800
DEFAULT_CHUNK_OVERLAP_TOKENS = 100
# Runtime identity is a digest of rule versions, tokenizer bytes, and limits.
CHUNKING_POLICY_VERSION = "markdown-clean-bge-v2:<digest>"


@dataclass(frozen=True)
class MarkdownDocument:
    # Represents exactly one validated source file before any chunking occurs.
    document_id: str
    file_name: str
    relative_path: str
    content_hash: str
    text: str


@dataclass(frozen=True)
class MarkdownChunk:
    # Field order and invariants are identical to the LlamaIndex consumer contract.
    document_id: str
    chunk_id: str
    chunk_index: int
    text: str
    source_path: str
    content_hash: str
    chunking_policy_version: str
    token_count: int
    heading_path: tuple[str, ...]
    start_offset: int
    end_offset: int


@dataclass(frozen=True)
class TokenizedText:
    token_ids: Sequence[int]
    offsets: Sequence[tuple[int, int]]


class MarkdownTokenizer(Protocol):
    # Project-owned injected boundary; the chunker owns selection and configuration.
    def encode(self, text: str) -> TokenizedText: ...


@dataclass(frozen=True)
class IndexDocumentResult:
    # Returned by the synchronous API workflow so callers can distinguish no-op from write.
    document_id: str
    content_hash: str
    status: Literal["indexed", "unchanged"]
    chunk_count: int
```

| Type | Invariant |
| --- | --- |
| `MarkdownDocument.file_name` | one relative `.md` filename only; no absolute path, separator traversal, or directory |
| `MarkdownDocument.relative_path` / `MarkdownChunk.source_path` | the same normalized POSIX-style path relative to `data/documents/`; for this one-filename MVP it equals `file_name` |
| `MarkdownDocument.content_hash` | SHA-256 of raw UTF-8 file text; no normalization before hashing |
| `MarkdownChunk` | field names, field order, and invariants exactly match `docs/llamaindex-rag-design.md` |
| `MarkdownChunk.text` | non-blank exact substring of cleaned Markdown; never tokenizer-decoded or summarized |
| `MarkdownChunk.start_offset/end_offset` | half-open raw-source span mapped from cleaned boundaries |
| `MarkdownChunk.chunk_id` | `{document_id}:{content_hash[:12]}:{chunk_index}` |

## 2. Source-resolution interface

**Owner:** `loaders/markdown_source.py`.

```python
class DocumentNameError(Exception): ...
class UnsupportedDocumentTypeError(DocumentNameError): ...
class DocumentNotFoundError(Exception): ...
class DocumentEncodingError(Exception): ...
class DocumentReadError(Exception): ...


def resolve_markdown_path(*, file_name: str) -> Path:
    """Added for MVP safety: resolve one API filename under data/documents only."""


def read_markdown_document(*, file_name: str) -> MarkdownDocument:
    """Read UTF-8 source text and derive stable document/content identities."""
```

| Function | Input | Output | Reject / raise |
| --- | --- | --- | --- |
| `resolve_markdown_path` | `file_name` from API | existing regular-file `Path` whose resolved target remains below `data/documents/` | blank name, any `/` or `\\`, absolute/drive/UNC path, `.` or `..`, directory/symlink escape → `DocumentNameError`; suffix other than case-insensitive `.md` → `UnsupportedDocumentTypeError`; missing file → `DocumentNotFoundError` |
| `read_markdown_document` | validated filename | `MarkdownDocument` | invalid UTF-8 → `DocumentEncodingError`; other open/read failure → `DocumentReadError` |

Required identity derivation:

```python
# Stable document identity follows the fixed relative source path, not file content.
document_id = sha256(relative_path.encode("utf-8")).hexdigest()

# Content identity changes whenever raw Markdown content changes.
content_hash = sha256(text.encode("utf-8")).hexdigest()
```

**Forbidden:** `os.getenv`, arbitrary user-supplied paths, recursive discovery,
`SimpleDirectoryReader`, `MarkdownReader`, and any LlamaIndex reader. The loader
performs a plain UTF-8 text read only; there is no Markdown parser abstraction in
the MVP.

## 3. Tokenizer and chunking interface

**Owner:** `chunkers/markdown_chunker.py`. The project chunker owns tokenizer
selection and injects one configured `MarkdownTokenizer`; LlamaIndex, embedding
providers, loaders, and API code neither select nor call it. The concrete
implementation must be deterministic and pinned with the first implementation.
Changing tokenizer implementation/configuration changes
`CHUNKING_POLICY_VERSION` and therefore triggers re-indexing even when
`content_hash` is unchanged.

```python
class ChunkingError(Exception): ...


def chunk_markdown(
    *,
    document: MarkdownDocument,
    tokenizer: MarkdownTokenizer,
    max_tokens: int = DEFAULT_MAX_CHUNK_TOKENS,
    overlap_tokens: int = DEFAULT_CHUNK_OVERLAP_TOKENS,
) -> Sequence[MarkdownChunk]:
    """Slice raw Markdown by headings first, then token windows for oversized sections."""
```

| Parameter | Contract |
| --- | --- |
| `document` | output of `read_markdown_document`; this function never opens files |
| `tokenizer` | deterministic project-injected BGE-M3 tokenizer; `encode(text)` returns ordered token IDs plus monotonic offset pairs into that exact input |
| `max_tokens` | default `800`; positive integer; maximum token count returned for `chunk.text` |
| `overlap_tokens` | default `100`; `0 <= overlap_tokens < max_tokens` |
| return | ordered `MarkdownChunk` sequence with contiguous zero-based `chunk_index`; empty only for no indexable text |

### 3.1 Text fidelity and token offsets

Token counts and offset pairs come from `tokenizer.encode(cleaned_substring)`.
Token IDs and offset starts must be ordered and stay within the exact input.
Whitespace gaps between tokenizer offsets are assigned deterministically to
adjacent token windows; every candidate substring is retokenized before emit.
Token text reconstruction must never become chunk output.

For every emitted chunk, the chunker returns an exact contiguous substring of
`CleanedMarkdown.text`, then maps its boundaries back to the raw document. It
must verify:

```python
chunk.text == cleaned.text[clean_start:clean_end]
(chunk.start_offset, chunk.end_offset) == cleaned.source_span(clean_start, clean_end)
len(tokenizer.encode(chunk.text).token_ids) <= max_tokens
```

Cleaning may remove only the documented noise classes and always preserves a
raw boundary map. Overlap intentionally repeats an exact cleaned substring
between adjacent windows.

### 3.2 Heading-first section definition

A heading boundary is the start of a physical line matching ATX Markdown syntax
`^ {0,3}#{1,6}(?:[ \t]+|$)`. Setext headings, headings inside fenced code blocks,
and indented code are not boundaries in the MVP. Fence tracking recognizes
CommonMark-style backtick or tilde fences opened with up to three leading spaces
and closes only on a matching fence character with at least the opening length.
The heading line remains verbatim at the start of its section.

After fence-aware line classification, a stateful pass recognizes pipe tables
from a valid delimiter row even when the header/body omit leading or trailing
pipes. It also keeps lazy and indented list continuation lines, including
indented content after internal blank lines, attached until a new top-level
block. This prevents block-first splitting from fragmenting valid structures.

Sections are formed deterministically:

1. Text before the first heading is the preamble section; omit it only when its
   source span is empty.
2. Each heading starts a new section ending immediately before the next eligible
   heading, so consecutive headings create valid heading-only sections.
3. Blank lines belong to their surrounding source span and are never trimmed.
4. A section containing only whitespace, or only a heading plus whitespace, is
   not independently indexable. Preserve it by attaching it verbatim to the next
   indexable section; if none follows, attach it to the preceding emitted group.
5. Pack consecutive non-oversized sections greedily in source order while the
   exact combined source span is at most `max_tokens`. Never skip intervening
   text or reorder sections. Start a new group before the first section that
   would exceed the limit.
6. A section whose cleaned span exceeds `max_tokens` is never packed with a
   neighbor. First split it at compatible Markdown block boundaries (fenced
   code, table, list, quote, indented code, HTML, or prose) and greedily pack
   under-limit blocks. Only a block that itself exceeds the limit uses token
   windows. After the first window, each window starts `overlap_tokens` tokens
   before the prior exclusive end. Clamp mapped character boundaries so each
   output is non-blank, advances, and satisfies the token maximum.

If attaching a non-indexable edge section would make its neighbor oversized,
the combined exact span is treated as one oversized section and uses the same
block-first rule. Packing does not add overlap; overlap applies only within an
oversized block. These rules produce identical chunks for identical text,
tokenizer, limits, and policy version.

### 3.3 Empty and non-indexable documents

`""`, whitespace-only text, and text containing only headings plus whitespace
produce `chunks == ()`. They are valid documents, not `ChunkingError`. The
indexing workflow records a successful `indexed` state with `chunk_count=0` and
performs no vector insert. A changed document that becomes non-indexable still
deletes its prior vectors before recording success.

For every emitted chunk, set `source_path=document.relative_path`, copy
`document_id` and `content_hash`, set
`chunking_policy_version` to the computed policy identity, and derive `chunk_id`
from the document ID, first 12 content-hash characters, and `chunk_index`.

Raise `ChunkingError` for invalid limits, tokenizer failure, inability to map a
token boundary back to an exact advancing source span, or any postcondition
violation.

**Forbidden:** tokenizer-decoded output, non-adjacent/semantic deduplication,
rewriting code/table/list structure, LangExtract, semantic splitting, LLM calls,
or LlamaIndex `NodeParser` / `IngestionPipeline`.

## 4. LlamaIndex handoff interface

**Owner:** `workflows/llamaindex_nodes.py`.

```python
from llama_index.core.schema import TextNode


def markdown_chunk_to_text_node(chunk: MarkdownChunk) -> TextNode:
    """Adapt one MVP chunk to the only LlamaIndex indexing primitive used here."""
```

Required mapping:

```python
# Added adapter boundary: LlamaIndex receives a stable ID and safe provenance only.
TextNode(
    text=chunk.text,
    id_=chunk.chunk_id,
    metadata={
        "document_id": chunk.document_id,
        "chunk_index": chunk.chunk_index,
        "source_path": chunk.source_path,
        "content_hash": chunk.content_hash,
        "chunking_policy_version": chunk.chunking_policy_version,
    },
)
```

`MarkdownChunk` is the MVP replacement for the future `CleanChunk`. When a
cleaning/extraction stage is introduced, it must add a new documented boundary
before this adapter; it must not silently mutate the current contract.

## 5. Synchronous indexing interface

**Owner:** `workflows/document_indexing.py`.

```python
class IndexingError(Exception): ...
class IndexDependencyError(IndexingError): ...
class IndexStateError(IndexingError): ...


async def index_document(*, file_name: str) -> IndexDocumentResult:
    """Run the complete one-file MVP ingestion flow and return its final state."""
```

An unchanged result requires an SQLite row with `status="indexed"`, matching
`content_hash`, and matching `chunking_policy_version`. A tokenizer, tokenizer
configuration, chunk-limit, overlap, or heading-rule change must increment the
policy version; that mismatch is a re-index trigger even if raw content is
unchanged.

### 5.1 Required operation order

SQLite and Chroma cannot share a transaction. The workflow therefore follows
this observable order and never claims cross-store atomicity:

1. Read the current document and derive its identities without mutating either
   store. Read/identity failure leaves the prior indexed version and SQLite row
   untouched.
2. If hash and policy match a successful row, return `unchanged` with the stored
   chunk count; do not call delete, embed, or insert. Otherwise finish chunking
   before continuing so invalid server/tokenizer configuration cannot delete the
   active vectors.
3. In one SQLite transaction, upsert the attempt fields (`attempted_content_hash`,
   attempted policy, `status="indexing"`, start time, null `error_code`). Keep
   prior `indexed_*` fields only as historical last-success data; they do not
   authorize reads while status is not `indexed`.
4. Delete all Chroma chunks for `document_id`. Only after deletion reports
   success may writing begin. No old chunk IDs are retained for rollback.
5. If the new chunk sequence is non-empty, synchronously map and write all
   chunks. If it is empty, skip embedding/vector insertion.
6. Only after the complete vector write succeeds, commit one SQLite transaction
   that copies attempted identity into `indexed_content_hash` and
   `indexed_chunking_policy_version`, sets `chunk_count`, `status="indexed"`,
   `indexed_at`, and clears attempt/error fields. Then return `status="indexed"`.
7. On any delete or write failure, make a best-effort delete by `document_id` to
   remove partial new vectors, then attempt one SQLite transaction that sets
   `status="failed"`, retains the attempted identity and a safe `error_code`, and
   sets active `chunk_count=0`; last-success fields may remain for audit but are
   not an active-version or rollback claim. If SQLite itself is unavailable, the
   state update is best-effort and the row may remain `indexing`; that status is
   still unavailable, ineligible for `unchanged`, and retryable. Raise
   `IndexDependencyError` (or a more specific typed dependency error) while
   preserving the original cause internally.

Retries always restart at step 1. A `failed` or `indexing` row is never eligible
for `unchanged`; retry deletes by `document_id` before writing. Concurrent
requests for the same `document_id` are serialized by the repository/workflow;
if that guarantee cannot be acquired, raise `IndexStateError` rather than run two
mutations.

There is intentionally no queue, worker, polling endpoint, background task, or
old-version rollback. After a changed attempt reaches deletion, retrieval must
treat any SQLite status other than `indexed` as unavailable for that document.

## 6. API contract

**Owner:** `api/documents.py`.

```python
from pydantic import BaseModel, Field


class ErrorDetail(BaseModel):
    code: str
    message: str


class ErrorResponse(BaseModel):
    error: ErrorDetail


class IndexDocumentRequest(BaseModel):
    # Callers provide a filename, never a filesystem path.
    file_name: str = Field(min_length=1)


class IndexDocumentResponse(BaseModel):
    document_id: str
    content_hash: str
    status: Literal["indexed", "unchanged"]
    chunk_count: int
```

`POST /documents/index` returns `200 IndexDocumentResponse` on success. Known
failures map exactly as follows; every error body is `ErrorResponse`, messages
are safe and stable enough for display, and no filesystem/provider detail is
included.

| Domain failure | HTTP | `error.code` |
| --- | ---: | --- |
| Pydantic request-shape validation | 422 | `invalid_request` |
| `DocumentNameError` (blank after validation, separator/path escape, directory) | 400 | `invalid_document_name` |
| `UnsupportedDocumentTypeError` (non-`.md` extension) | 400 | `unsupported_document_type` |
| `DocumentNotFoundError` | 404 | `document_not_found` |
| `DocumentEncodingError` | 422 | `invalid_document_encoding` |
| `DocumentReadError` | 503 | `document_read_unavailable` |
| `ChunkingError` caused by invalid server configuration/tokenizer | 500 | `chunking_failed` |
| `IndexStateError` (same-document mutation cannot be serialized) | 409 | `document_index_conflict` |
| embedding, vector-store, or retryable SQLite `IndexDependencyError` | 503 | `index_dependency_unavailable` |
| uncaught failure | 500 | `internal_error` |

The router catches only typed domain failures plus one final unexpected-error
handler, logs once with correlation ID, and preserves causes internally. It only
validates DTOs and maps failures; it never reads files, splits text, imports
LlamaIndex, or calls Chroma directly.

## 7. SQLite metadata contract

**Owner:** database/repository layer; SQLite is the document-state source of truth.

| Field | Meaning |
| --- | --- |
| `document_id` | primary identity derived from relative source path |
| `source_path` | filename relative to `data/documents/` |
| `indexed_content_hash` | raw content hash of the last fully successful vector write; nullable before first success |
| `indexed_chunking_policy_version` | policy version of the last fully successful vector write |
| `attempted_content_hash` | hash currently indexing or most recently failed |
| `attempted_chunking_policy_version` | policy currently indexing or most recently failed |
| `chunk_count` | active successful vector count; zero while `indexing` or `failed` |
| `status` | `indexing`, `indexed`, or `failed`; only `indexed` is queryable/eligible for unchanged |
| `indexed_at` | timezone-aware UTC timestamp of last success |
| `attempt_started_at` | timezone-aware UTC timestamp of current/last attempt |
| `error_code` | safe failure code; never provider payload or stack trace |

One relational transaction updates one attempt transition, but no transaction
spans SQLite and Chroma. Repository methods must expose the state transitions
above rather than a generic row update that could publish success early.

## 8. Logging and tests

| Area | Required contract |
| --- | --- |
| Logging | log correlation ID, filename/relative source path, document ID, content-hash prefix, policy version, status transition, chunk count, duration, and safe error code; never raw Markdown, token IDs, full host paths, stack traces in responses, or provider payloads |
| Unit tests | reject absolute/drive/UNC/separator/traversal/directory/symlink-escape/non-Markdown paths; UTF-8 read; stable IDs; tokenizer ownership and invalid limits; preamble/consecutive headings/fenced pseudo-headings/heading-only edges; greedy small-section packing; exact source-substring fidelity; oversized overlap and token maximum; empty/whitespace/heading-only zero chunks; unchanged hash+policy no-op; policy-change re-index; changed and changed-to-empty delete-then-write ordering; delete/write/partial-write SQLite failed state; retry; concurrent conflict; every typed HTTP mapping and standard error body |
| Test doubles | fake deterministic tokenizer with offset-observable tokens, vector store, embedding, repository, and LlamaIndex index adapter; no default network or paid calls |

No lint, type-check, or test commands exist at design time. The first backend
implementation must declare them in `pyproject.toml`; this document does not
claim those checks have run.

## 9. Explicit future boundaries

| Future capability | New boundary required before enabling |
| --- | --- |
| semantic or model-driven cleaning | separately designed transformer after the conservative preprocess layer |
| LangExtract | structured-extraction stage after a separate design/task |
| PDF / HTML | format-specific parser contract |
| batch / directory ingestion | document-discovery and job/result contract |
| object storage / database source | source adapter contract replacing fixed directory resolver |
| async indexing | job state, queue, retry, polling/streaming contract |
