# Markdown Chunking And Cleaning Implementation Plan

1. Add failing cleaner/tokenizer/chunker contract tests.
   - Cover raw-offset mapping, invisible characters, blank runs, conservative prose deduplication, protected Markdown structures, fenced pseudo-headings, heading paths, greedy section packing, real token ceilings, oversized overlap, Unicode, determinism, and invalid tokenizer offsets.
2. Implement the pure preprocessing and model-tokenizer boundaries.
   - Add `preprocess/markdown_cleaner.py` and the offset-aware tokenizer adapter.
   - Add typed settings for the local tokenizer path and chunk limits; update `.env.example` and direct dependencies.
3. Replace the prototype chunker with one injected `MarkdownChunker`.
   - Implement fence-aware section scanning, heading hierarchy, greedy packing, token-window fallback, policy identity, and postcondition checks.
   - Remove production use of `CharacterTokenizer`.
4. Propagate the expanded `MarkdownChunk` contract.
   - Update LlamaIndex metadata, document detail DTOs, graph indexing vectors, all constructors/fixtures, and empty-document policy handling.
5. Persist provenance metadata.
   - Extend `ChunkRecord` and repository writes.
   - Add an Alembic revision for token count, heading path, start offset, and end offset; test upgrade/downgrade through the existing migration helpers.
6. Verify automatic reindex compatibility.
   - Add sync and graph tests proving content-equal documents rebuild when policy/tokenizer/config changes and remain unchanged only when the complete identity matches.
   - Derive direct collection names from policy identity and reconcile indexed graph policy mismatches into one reusable startup job.
   - Cover stateful tables without edge pipes and multiline list continuations.
7. Synchronize specifications and design docs with the new preprocess boundary and policy behavior.
8. Run the full quality gate.
   - `uv run ruff check src tests`
   - `uv run mypy`
   - `uv run pytest`
   - `uv run alembic upgrade head` against an isolated temporary SQLite URL, followed by downgrade/upgrade smoke validation.

## Risk And Rollback Points

- Token-window offset bugs can violate the hard limit or source traceability; do not propagate contract changes until focused chunker tests pass.
- Contract propagation touches synchronous and graph paths; use repository and workflow tests before the full suite.
- Apply the migration only after model/repository tests agree. The downgrade removes only the four new chunk columns.
- Do not alter or delete existing local SQLite/Chroma data during tests; all migration and integration checks use temporary paths.
