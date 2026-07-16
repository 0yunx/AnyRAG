# LlamaIndex Foundation Implementation Plan

1. Add pinned `llama-index-core`, pytest, and a type/lint toolchain to
   `pyproject.toml`.
2. Create `src/backend/core/contracts.py` with `MarkdownChunk` and typed errors.
3. Create node-mapping and index-construction workflow modules with comments
   explaining their boundary choices.
4. Add deterministic fake dependencies and tests for mapping, validation, and
   the absence of global Settings mutation.
5. Run lint, type check, and pytest; do not call a network or load `.env`.

## Rollback

All new files are isolated under `src/backend/` and can be removed individually
if the pinned LlamaIndex API does not match the design contract.
