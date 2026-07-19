# Complete Graph Vector Store Roadmap

## Goal

Close unfinished requirements from archived task `07-18-entity-relation-vector-stores`
without regressing graph indexing or mixed retrieval.

## Child Tasks

1. `async-persistence-workspace`: async SQLAlchemy boundary and workspace constraints.
2. `generation-gc-recovery`: leased GC, retention, recovery, and rebuild state.
3. `llm-processing-reliability`: retry/cache for extraction, summaries, and keywords.
4. `secure-local-reranker`: authorized pinned and verified local model installation.
5. `health-admin-reindex`: dependency health, admin operations, and resumable reindex.
6. `recovery-live-verification`: offline crash matrix and opt-in live smoke tests.

## Acceptance Criteria

- All child criteria pass and map to archived PRD R1-R10.
- SQL remains authoritative for active chunk text and graph provenance.
- Workspace boundaries cover persistence, cache, lease, pointer, and job operations.
- Stale generations cannot publish; GC cannot delete active or protected vectors.
- Normal queries never download models or trigger full reindexing.
- Required dependency failures return 503; optional failures return degraded 200.
- Offline tests remain credential-free and live tests are opt-in.
- Existing API fields and defaults remain backward compatible.

## Out of Scope

- MySQL runtime deployment, a second vector database, fuzzy aliases, directed relations,
  BM25, semantic incremental indexing, or full RBAC.
