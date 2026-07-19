# Async Persistence and Workspace Isolation

## Goal

Make document and graph persistence consistently async SQLAlchemy and enforce workspace isolation.

## Requirements

- Route async APIs through an `AsyncSession` repository without synchronous DB calls.
- Scope document identity, source uniqueness, attempts, generations, chunks, evidence,
  pointers, leases, caches, and jobs by `workspace_id`.
- Keep portable SQLAlchemy types and `default` workspace compatibility.
- Put workspace predicates on every read, write, delete, lease, and join.

## Acceptance Criteria

- Two workspaces can use the same source path without collision.
- Cross-workspace records are invisible to retrieval, deletion, cache, lease, and GC.
- Existing default data migrates without loss.
- Tests cover isolation, concurrent leases, async APIs, and backward compatibility.
