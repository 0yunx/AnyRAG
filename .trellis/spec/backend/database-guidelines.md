# Backend Database Guidelines

## Current decision

SQLite is the MVP relational database and its URL comes from .env. It stores document metadata, ingestion status, source paths, and references that connect documents to ChromaDB vector IDs. ChromaDB owns vectors and retrieval metadata; it is not the system of record for application metadata.

MySQL is a future deployment target, not an MVP dependency. Avoid SQLite-only assumptions that would block migration.

## Rules

- Use lowercase snake_case tables/columns and id primary keys.
- Store UTC timestamps with explicit timezone semantics.
- Store a safe source path and metadata, never secrets, full .env values, or unrestricted file content.
- Use one transaction for relational changes in one ingestion attempt. If indexing fails, persist a failed/retryable status rather than success.
- Parameterize every query; never interpolate SQL strings.

## Migrations and mistakes

Select the ORM and migration tool with the first database implementation and record it here. Do not let application startup silently mutate an existing schema with ad-hoc CREATE TABLE calls.

Do not couple API schemas to database rows, commit SQLite/Chroma persistence files, or assume an ingestion is atomic across SQLite and ChromaDB.

## Conversation history persistence

Conversation sessions and turns live in the same SQLite database as graph
metadata, but in a dedicated module (`persistence/conversation_models.py`) so
the conversation boundary does not bloat `models.py` (indexing state).

- Tables are `conversation_sessions` (workspace-scoped) and `conversation_turns`
  (one row per question-answer turn, storing the full request and response
  snapshot: question, mode, retrieval_mode, top_k, status, answer,
  `sources_json` serialized citation snapshot, optional error/request_id).
- Cascade delete is explicit in the repository (`delete_session` deletes turns
  then the session in one transaction); do not rely on SQLite's per-connection
  `PRAGMA foreign_keys` for cascade behavior.
- `turn_no` is a session-local autoincrement maintained by the repository
  (`max(turn_no) + 1`), enforced by a unique constraint.
- Sessions are workspace-scoped; repositories take a `workspace_id` and never
  read or write another workspace's rows.
- Persistence of a turn never blocks the answer: a failure is logged and
  swallowed so a conversation store error cannot break a RAG/Agent response.
