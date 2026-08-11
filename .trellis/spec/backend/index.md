# Backend Development Guidelines

## Scope

This is the MVP baseline agreed on 2026-07-15. The repository currently has only the temporary main.py entry point; the first implementation must establish these patterns and later add real source references.

The backend is Python 3.13+ with FastAPI. LlamaIndex orchestrates RAG, LangChain is limited to optional agents/tools, ChromaDB is the MVP vector store, SQLite stores relational metadata, and Markdown is the only supported document type.

## Guides

| Guide | Purpose |
| --- | --- |
| [Directory structure](./directory-structure.md) | RAG module ownership |
| [Database](./database-guidelines.md) | SQLite metadata and migrations |
| [Embedding and storage](./embedding-storage-guidelines.md) | OpenAI-compatible BGE-M3, Chroma/Qdrant adapters, Redis caches, and SQLite coordination |
| [Graph-aware retrieval](./graph-retrieval-guidelines.md) | SQL-authoritative one-hop expansion, subset selection, provenance, and prompt budgets |
| [FastAPI API](./api-guidelines.md) | MVP routes, DTOs, lifespan, and HTTP error mapping |
| [Application configuration](../../../docs/application-configuration-design.md) | `.env` keys and composition boundary |
| [Errors](./error-handling.md) | Domain and HTTP failures |
| [Logging](./logging-guidelines.md) | Safe operational logs |
| [LlamaIndex](./llamaindex-guidelines.md) | RAG engine boundaries and usage |
| [Markdown ingestion](./markdown-ingestion-guidelines.md) | Fixed-directory MVP source-to-index contract |
| [Unified source ingestion](./unified-source-ingestion-guidelines.md) | Format-neutral Parser, provenance, source generations, vector manifests, and active visibility |
| [Quality](./quality-guidelines.md) | Tests and review |
| [Agent context compression](./agent-context-guidelines.md) | KV-cache-aware layout, three-layer compaction, archive chain, circuit breaker |

## Pre-Development Checklist

- Read directory structure and errors for every backend change.
- Read `llamaindex-guidelines.md` before changing RAG ingestion, retrieval, or
  answer synthesis.
- Read `markdown-ingestion-guidelines.md` before changing Markdown source
  loading, chunking, or indexing.
- Read `unified-source-ingestion-guidelines.md` before adding a Parser/format or
  changing prepared snapshots, source publication, reindex cutover, or active
  source retrieval.
- Read database guidance before changing persisted metadata.
- Read `embedding-storage-guidelines.md` before changing embedding, Chroma, or
  SQLite ingestion coordination.
- Read `graph-retrieval-guidelines.md` before changing graph query expansion,
  mixed retrieval, graph-related chunk selection, or structured graph prompts.
- Read `api-guidelines.md` before changing FastAPI routes, DTOs, or lifespan
  dependencies.
- Load provider credentials and connection strings from .env; never commit them.
- Read `docs/application-configuration-design.md` before changing `.env` keys,
  provider endpoints, model names, or persistence locations.
- Read quality guidance before tests or review.
- Read `agent-context-guidelines.md` before changing agent message history,
  retrieval injection, memory, or summarization/compaction.

## Quality Check

Run the checks declared in pyproject.toml once the first backend toolchain is added. For ingestion/retrieval changes, trace source → parse → chunk → embed → vector store → API.
