# Define Embedding and Storage Contracts

## Goal

Publish an interface-first MVP design under `docs/` for the path from a
project-owned `MarkdownChunk` to embeddings, persistent local ChromaDB vectors,
and SQLite ingestion metadata. The design must let the existing Markdown
ingestion and LlamaIndex contracts be implemented without leaking provider or
database clients into workflows or FastAPI routes.

## Confirmed Facts

- Markdown ingestion has already defined stable document, content, and chunk
  identities plus synchronous delete-then-write re-indexing.
- LlamaIndex receives completed `MarkdownChunk` values as `TextNode` objects;
  it owns index/query orchestration but not embedding-provider selection or
  Chroma client/collection lifecycle.
- The MVP uses a local persistent Chroma deployment, not a separately operated
  Chroma server. SQLite remains the relational metadata source of truth, and
  its URL is loaded from `.env`.
- Embeddings use the OpenAI-compatible protocol, so SiliconFlow is configured
  through an API key, base URL, and model name without a SiliconFlow-specific
  adapter. The first model is `BAAI/bge-m3`, whose dense-vector dimension is
  expected to be 1024 and must be validated at the boundary.
- The composition module is the only layer that reads environment variables and
  constructs concrete dependencies. `embeddings/` owns provider adapters;
  `vector_store/` owns Chroma; persistence repositories own SQLite.
- The current project has no backend implementation or runtime dependencies.
- LangExtract, reranking, Redis, external observability, MySQL, Qdrant, and
  external/paid API calls in default tests are out of scope.

## Requirements

- Define OpenAI-compatible embedding request/result/failure contracts, one
  protocol adapter, batching rules, vector-dimension validation, and test
  doubles. The adapter must not assume the endpoint is OpenAI-operated.
- Define local persistent Chroma client and collection construction, collection
  metadata, vector IDs, document-level deletion, upsert/write behavior, and
  Chroma error mapping.
- Define SQLite document/index-attempt metadata schema and repository
  interfaces, including `indexed`, `unchanged`, and retryable `failed` states.
- Define the exact ingestion coordination order across SQLite and Chroma:
  content/policy no-op check, stale-vector deletion, new-vector write, and
  durable outcome recording. It must make partial failures visible and
  retryable without claiming cross-store atomicity.
- Replace stale remote-Chroma `host`/`port` configuration assumptions in the
  LlamaIndex contract with the approved local-persistence boundary.
- Keep Python interface examples annotated so later implementation work is
  readable version by version.

## Acceptance Criteria

- [x] A `docs/` interface contract covers Embedding, ChromaDB, SQLite, and
      their ingestion coordination boundary.
- [x] The contract states all public inputs, outputs, ownership, stable IDs,
      failure types, and prohibited dependencies.
- [x] Persistent-local Chroma configuration is explicit and contradicts no
      existing Markdown or LlamaIndex design rule.
- [x] SQLite is the metadata source of truth; Chroma remains the vector and
      retrieval-metadata store.
- [x] Re-indexing, partial failure, retry, and no-op outcomes are deterministic
      and testable without network access.
- [x] The OpenAI-compatible embedding configuration, including API key, base
      URL, and model name, is explicit; SiliconFlow can supply those values
      without a provider-specific code path.

## Open Questions

No blocking open questions remain.
