# Define FastAPI MVP Contract

## Goal

Publish an interface-first FastAPI design under `docs/` that exposes the
completed Markdown indexing and LlamaIndex RAG-answer workflows without
leaking provider, Chroma, SQLite, or LlamaIndex types through HTTP.

## Confirmed Facts

- The MVP indexes one filename from `data/documents/` synchronously and
  returns `indexed` or `unchanged`.
- Querying calls the LlamaIndex RAG workflow and returns its answer plus safe
  source citations.
- The API owns Pydantic DTO validation and domain-error mapping only; it never
  reads files, environment variables, databases, provider SDKs, or Chroma.
- The initial API is synchronous JSON. It has exactly `GET /health`,
  `POST /documents/index`, and `POST /rag/ask`; no upload, streaming,
  authentication, background job, polling, pagination, or CORS policy is part
  of this MVP.
- Every error uses the existing stable `{ "error": { "code", "message" } }`
  envelope and never reveals paths, document text, provider payloads, secrets,
  or stack traces.

## Requirements

- Define DTOs, route signatures, successful status codes, and validation rules.
- Define workflow dependency injection and application lifespan behavior.
- Define complete typed-domain-error to HTTP error mapping and correlation-ID
  logging boundary.
- Define source citation output, health semantics, and no-content-leak rules.
- Keep examples annotated for version-by-version code review.

## Acceptance Criteria

- [x] A `docs/` interface contract covers all three MVP routes and their DTOs.
- [x] No API contract leaks internal clients, LlamaIndex objects, filesystem
      paths, secret configuration, or raw unbounded chunk text.
- [x] All documented failure cases map to stable HTTP status/error codes.
- [x] Contract behavior agrees with Markdown ingestion, embedding/storage, and
      LlamaIndex designs.

## Open Questions

No blocking open questions remain.
