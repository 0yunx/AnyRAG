# Markdown Ingestion MVP Plan

1. Implement/test fixed-root Markdown source resolution, decoding, and IDs.
2. Implement/test a deterministic tokenizer and heading-first chunking.
3. Verify chunks through the existing LlamaIndex node mapper.
4. Run pytest, ruff, and mypy without `.env` or network access.
