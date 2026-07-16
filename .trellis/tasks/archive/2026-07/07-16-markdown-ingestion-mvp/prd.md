# Implement Markdown Ingestion MVP

## Goal

Implement the project-owned Markdown source boundary and heading-first chunker
that produces `MarkdownChunk` values for the existing LlamaIndex foundation.

## Requirements

- Accept one filename only beneath fixed `data/documents/`; read UTF-8 Markdown
  and derive documented IDs without using LlamaIndex readers.
- Preserve exact source text in deterministic heading-first chunks and reject
  unsafe input/invalid tokenizer configuration.
- Keep the implementation offline and use tests/fakes only.

## Acceptance Criteria

- [ ] Safe source resolution and UTF-8 loading meet the design contract.
- [ ] Chunking emits stable `MarkdownChunk` values with exact source text.
- [ ] Existing LlamaIndex node mapping accepts produced chunks.
- [ ] pytest, ruff, and mypy pass without external services.
