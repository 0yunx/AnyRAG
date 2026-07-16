# LlamaIndex Foundation Design

## Boundaries

`src/backend/workflows/llamaindex_nodes.py` owns mapping a project-owned
`MarkdownChunk` to `TextNode`. `src/backend/workflows/llamaindex_index.py`
owns empty-index construction. `src/backend/core/contracts.py` owns the shared
value types. The composition boundary injects a `BaseEmbedding` and
`BasePydanticVectorStore`; neither workflow constructs providers or writes
global `Settings`.

## Data Flow

```text
MarkdownChunk (test fixture) → markdown_chunk_to_text_node → TextNode
injected fake embedding + fake vector store → StorageContext → empty VectorStoreIndex
```

The slice has no loader, chunker, persistence, HTTP, or external service. It
validates the handoff shape required by the later ingestion workflow.

## Compatibility

Use `llama-index-core` only in this slice. Provider and Chroma integration
packages are deferred until their own real boundaries are implemented.

## Failure Shape

Blank text, absent/unsafe provenance, or malformed chunk identity raises
`RagIngestionError`. Construction faults propagate as typed configuration
errors in a later composition slice; tests use only deterministic fakes.
