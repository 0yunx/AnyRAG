# Implement LlamaIndex MVP Foundation

## Goal

Begin the backend MVP with the smallest executable LlamaIndex foundation that
honors the approved contracts, rather than creating empty directories or
implementing the entire RAG stack at once.

## Confirmed Facts

- The repository has no `src/backend/` implementation and has no runtime
  dependencies. `main.py` is only a temporary print scaffold.
- LlamaIndex owns project `TextNode` indexing, retrieval, answer synthesis, and
  source-node mapping. The project owns Markdown loading/chunking, provider
  configuration, Chroma lifecycle, SQLite metadata, FastAPI, and Agent logic.
- The MVP uses OpenAI-compatible endpoints, SiliconFlow configuration,
  `BAAI/bge-m3`, local persistent Chroma, SQLite, and Markdown only.
- Existing documents define the public construction, node-mapping, indexing,
  querying, API, configuration, and storage contracts.
- New or refactored code must explain its intent and key design choice with
  concise nearby comments.

## Requirements

- Create only the concrete modules needed by the chosen first vertical slice.
- Install pinned runtime and development dependencies only after their exact
  responsibility is established.
- Preserve explicit dependency injection; no global LlamaIndex `Settings`.
- Add runnable validation/tests appropriate to the implemented slice; no
  default network or paid API calls.

## Requirements

- The first vertical slice consists only of project types/dependency injection,
  `MarkdownChunk → TextNode` mapping, explicit empty `VectorStoreIndex`
  construction, and fake embedding/vector-store tests.
- It must not connect to SiliconFlow, Chroma, SQLite, a Markdown file, or
  FastAPI. Those are separate later slices.

## Acceptance Criteria

- [ ] `src/backend/` contains only the foundation modules required by this
      slice, each with intent comments for review.
- [ ] A project `MarkdownChunk` maps to one `TextNode` with its stable ID and
      safe provenance metadata.
- [ ] Index construction accepts injected dependencies and does not mutate
      global LlamaIndex settings.
- [ ] Tests execute without network, API keys, Chroma, SQLite, or filesystem
      ingestion.

## Open Questions

No blocking open questions remain.
