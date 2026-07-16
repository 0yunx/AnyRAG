# Implement Persistent Indexing MVP

## Goal

Connect completed Markdown chunks to OpenAI-compatible embeddings, local
persistent Chroma, and SQLite metadata without external calls in tests.

## Requirements

- Load validated `.env` settings only in composition code.
- Use `BAAI/bge-m3` and local Chroma persistence from configuration.
- Record retryable document indexing state in SQLite.

## Acceptance Criteria

- [ ] Configuration and dependency factories are typed and secret-safe.
- [ ] Local Chroma collection validates compatible model/dimension metadata.
- [ ] Tests use fakes and make no paid network requests.
