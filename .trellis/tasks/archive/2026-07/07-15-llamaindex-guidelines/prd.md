# Define LlamaIndex Backend Guidelines

## Goal

Research LlamaIndex documentation and source behavior, then create a
project-specific Markdown guide that defines exactly how AnyRAG uses it. The
guide is a behavioral contract for future backend work, not an implementation
task. It also produces a learning-oriented guide covering all 14 DeepWiki
top-level chapters and their listed design subpages.

## Confirmed Facts

- The backend is Python 3.13+ and will use FastAPI.
- LlamaIndex is the RAG pipeline/orchestration framework, not a replacement
  for the project's parsing, cleaning, chunking, API, or agent layers.
- LangChain is restricted to optional agents and tools.
- The MVP accepts Markdown only, uses ChromaDB for vectors, SQLite for
  relational metadata, local filesystem paths for source documents, and API
  configuration through .env.
- LangExtract-based structured extraction is explicitly out of scope for the
  MVP and must not be introduced as a dependency or workflow stage.
- No backend implementation or installed runtime dependencies exist yet.
- Markdown is parsed, cleaned, and chunked by project-owned layers before it
  reaches LlamaIndex. LlamaIndex receives the cleaned chunks/nodes.
- LlamaIndex owns index-level orchestration over those chunks. The resulting
  index/vector records are persisted through the project's ChromaDB boundary.
- The evidence base is DeepWiki's `run-llama/llama_index` index at commit
  `7fd33e` (indexed 2026-07-06), covering the core framework, data flow,
  indexing/query engines, storage, settings, ingestion, workflows, agents,
  provider integrations, instrumentation, and test system.
- Upstream's core abstraction is provider-neutral. Core imports use
  `llama_index.core`; concrete LLM, embedding, and vector-store integrations
  live in separately versioned packages.
- Upstream permits Document-to-Node splitting, transformation pipelines, and
  global `Settings` defaults. These are capabilities, not automatic ownership
  decisions for AnyRAG.
- Upstream's `VectorStoreIndex` coordinates embeddings and a vector-store
  interface, while `StorageContext` can also own document, index, and chat
  stores. It provides retrievers, query engines, and response synthesis.
- LlamaIndex owns the complete RAG answer path: retrieval, context assembly,
  prompt-driven response synthesis, and source-node output.
- LangChain owns Agent behavior: tools, multi-step reasoning, and Agent answers.
  An Agent may call the RAG API/workflow but must not reimplement LlamaIndex's
  index or query-engine logic.
- A single application-composition module loads .env with python-dotenv, reads
  provider and storage configuration through os.getenv(), creates concrete
  LlamaIndex dependencies, and injects them explicitly into RAG workflows.
- Workflow modules must not read environment variables or mutate global
  LlamaIndex Settings for request-scoped configuration.
- Previously captured research covers MVP-relevant pages but does not yet cover
  the entire DeepWiki chapter tree.

## Requirements

- Analyze the supplied LlamaIndex documentation and source behavior before
  writing project rules.
- Specify LlamaIndex ownership boundaries relative to project-owned loaders,
  Markdown parsers, preprocessors, chunkers, embedding adapters, ChromaDB,
  FastAPI, and agents.
- Define the handoff from cleaned project chunks to LlamaIndex and from
  LlamaIndex indexing to the ChromaDB adapter.
- Deliberately include or reject relevant upstream facilities: Settings,
  IngestionPipeline, node parsers, StorageContext persistence, query engines,
  response synthesis, workflows, agents, instrumentation, and test doubles.
- Define the MVP ingestion and query orchestration conventions.
- Define configuration, dependency, error, logging, testing, and persistence
  rules that apply specifically to LlamaIndex integrations.
- Record only decisions agreed during this discussion; do not implement the
  backend or choose unrelated frontend conventions.
- Publish the resulting design/usage document under the project's `docs`
  directory, in addition to linking it from the backend Trellis spec.
- Define stable project-facing Python interface contracts for LlamaIndex
  construction, node mapping, indexing, querying, API DTO conversion, and
  LangChain Agent-to-RAG calls. Each contract must state parameters, return
  values, ownership, and failure behavior.
- Read all 14 DeepWiki top-level chapters and every listed design subpage.
- Create a learning-oriented Markdown guide under `docs` with each chapter's
  purpose, core abstractions, source links, and AnyRAG adoption/exclusion
  status. It must distinguish upstream framework behavior from project policy.
- Refactor the project-facing LlamaIndex design document into an interface-first
  contract. Replace explanatory prose with a compact interface catalogue where
  every boundary declares owner, inputs, outputs, allowed external calls,
  errors, and prohibited dependencies.

## Acceptance Criteria

- [x] A source-backed LlamaIndex guideline is added to the backend spec index.
- [x] A readable LlamaIndex design/usage document is added under `docs`.
- [x] The guideline defines the Markdown MVP data flow: project parsing,
      cleaning, and chunking → LlamaIndex → ChromaDB.
- [x] The guideline records agreed choices for configuration, persistence,
      error handling, observability, and tests.
- [x] The guideline cites the DeepWiki source baseline and distinguishes
      adopted facilities from deliberately excluded upstream facilities.
- [x] No rule conflicts with the existing backend, database, error, logging,
      or quality guidelines.
- [x] The design document contains typed interface contracts rather than only
      narrative rules.
- [x] A chapter-by-chapter learning guide covers all 14 DeepWiki chapters and
      their listed design subpages.
- [x] Every researched DeepWiki page is linked from the learning guide with an
      AnyRAG adoption/exclusion status.
- [x] The LlamaIndex design document is interface-first and can be used as an
      implementation contract without relying on narrative interpretation.

## Open Questions

No blocking open questions remain.
