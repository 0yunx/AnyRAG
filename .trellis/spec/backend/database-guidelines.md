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
