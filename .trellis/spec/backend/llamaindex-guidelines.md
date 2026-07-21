# LlamaIndex Guidelines

Read [the RAG design](../../../docs/llamaindex-rag-design.md) before changing
an ingestion, retrieval, or answer-synthesis path.

The design document's **Project-facing interface contracts** section is the
source of truth for constructor parameters, return values, and failure behavior.
Do not create an alternative factory, node mapper, indexing entry point, or RAG
answer interface without first updating that contract.

## Scope

LlamaIndex owns AnyRAG's RAG answer engine: `TextNode` indexing,
`VectorStoreIndex` retrieval, query-engine context assembly, response synthesis,
and source-node output. LangChain owns Agents only.

## Required boundaries

- Project loaders, Markdown parsers, preprocessors, and chunkers finish before
  LlamaIndex. Map each completed project chunk to one `TextNode`; do not use
  readers, node parsers, or `IngestionPipeline` to redo that work.
- Give every node a stable ID plus document/chunk/version metadata. Metadata
  must be safe to send to Chroma and safe to log.
- Construct `VectorStoreIndex`, the embedding model, and Chroma-backed
  `StorageContext` in the composition module; inject them into RAG workflows.
- Chroma client/collection code stays in `vector_store/`; provider adapters
  stay in `embeddings/`; LlamaIndex workflows construct neither.
- RAG workflows own query-engine creation and prompt selection. Convert
  LlamaIndex responses to project DTOs before the API or an Agent sees them.
- Every query workflow receives an explicit `InvocationContext` and writes one
  project-level LlamaIndex record.  Do not enable a global callback manager or
  duplicate LangChain model-call records.

## Configuration and storage

The composition module calls `load_dotenv()`, reads values with `os.getenv()`,
validates them at startup, builds dependencies, and injects them. Do not read
environment variables or mutate global `Settings` in workflows, routers,
retrievers, or tests.

SQLite is the relational metadata source of truth; Chroma stores vectors and
retrieval metadata. Do not call `StorageContext.persist()` in request paths or
create implicit local persistence directories.

## MVP exclusions and tests

No LlamaIndex Agents, AgentWorkflow, readers, node parsers, IngestionPipeline,
generic event workflows, graph/tree/summary indexes, or external observability
integrations. The MVP index is `VectorStoreIndex`.

Use fake LLM, embedding, and vector-store adapters. Test the node mapping,
metadata/source traceability, RAG answer/source DTO, failure modes, and absence
of global `Settings` mutation. Default tests must not contact external APIs.

> **Testing gotcha:** reading `Settings.embed_model` can itself resolve
> LlamaIndex's default OpenAI embedding and fail when that optional integration
> is intentionally absent. Foundation tests must pass an injected fake and
> assert that the cached global setting was not written, rather than accessing
> the public default-resolving property.

## Scenario: Explicit retrieve before answer synthesis

### 1. Scope / Trigger

Use when adding retrieval observability, evaluation, or a debug query endpoint.

### 2. Signatures

```python
RetrieveRagWorkflow.retrieve(...) -> RagRetrievalResult
MixedAnswerWorkflow.answer(...) -> RagAnswer
```

### 3. Contracts

- Retrieval owns vector recall, fusion/dedup, reranking, and `ContextBudgeter`.
- Answer synthesis receives the already-budgeted prompt and used contexts; it
  must not repeat retrieval, reranking, or token counting.
- Raw vector ranks/scores and source offsets are project DTOs. LlamaIndex or
  Chroma response objects do not cross into API/evaluation code.
- Invocation context remains explicit for both answer and debug requests.

### 4. Validation & Error Matrix

| Condition | Required result |
| --- | --- |
| no used context after budget | typed `no_match` retrieval result |
| invalid input-token budget | typed validation error at API boundary |
| vector/provider failure | typed retrieval failure; no silent empty result |
| answer generation failure | typed synthesis failure after retrieval result exists |

### 5. Good / Base / Bad Cases

- Good: one retrieval call produces diagnostics and the answer workflow uses its
  exact budgeted contexts.
- Base: debug mode stops before the answer model while preserving reranker and
  budget diagnostics.
- Bad: build a second query engine in the router or let the answer workflow
  perform a second retrieval pass.

### 6. Tests Required

- Fake retriever/reranker/budgeter tests assert one call per stage, rank mapping,
  budget inclusion, no-match, and source projection.
- API tests assert debug requests never invoke the generator.

### 7. Wrong vs Correct

Wrong: `ask()` calls retriever, and `/rag/retrieve` independently reimplements
the same provider/storage calls.

Correct: both handlers depend on one `RetrieveRagWorkflow`; only `ask()` adds
the injected answer generator.
