# Markdown Ingestion MVP Design

`loaders/markdown_source.py` owns fixed-root filename validation and raw UTF-8
reading. `chunkers/markdown_chunker.py` will own deterministic heading-first
splitting and return existing project `MarkdownChunk` values. The loader never
imports LlamaIndex; the existing workflow mapper is the only handoff.
