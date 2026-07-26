# Design: vector and cache storage infrastructure

## Architecture

The existing `AsyncVectorStore` protocol remains the business-facing port.
Concrete Chroma and Qdrant builders stay in `backend.vector_store`, and
`composition.py` selects one builder from typed settings. Dependency records
are annotated with the protocol, not adapter classes.

Redis is introduced behind two narrow cache ports:

- `ParserResultCache`: synchronous get/put of serialized parsed documents,
  called by the synchronous `IngestionService`.
- `RetrievalResultCache`: async get/put plus workspace-version invalidation,
  called around `MixedRetriever.retrieve`.

Disabled/no-op adapters are the default. The Redis adapters catch connection,
timeout, codec, and capacity failures and return a miss or no-op.

## Qdrant collection and payload rules

There are three physical collections, one for each `VectorKind`. Existing
`VectorCollectionIdentity.physical_name` continues to encode immutable
identity, preventing incompatible model/schema combinations from sharing a
collection.

Qdrant 1.16+ collection metadata stores the complete identity dictionary:

```text
schema_version
vector_kind
embedding_protocol
embedding_model
embedding_dimension
metric
```

This uses the collection metadata API released in Qdrant 1.16.0. The adapter
compares metadata and vector configuration on startup and refuses a mismatch.

Qdrant accepts integer or UUID point IDs, while AnyRAG physical IDs are opaque
strings. The adapter maps each physical ID deterministically to UUIDv5 and
retains the original value in payload:

```text
logical_id       keyword indexed
physical_id      original AnyRAG physical identity
workspace_id     keyword indexed
content
<safe domain metadata>
```

All logical lookup/search/delete filters are an AND of `workspace_id` and the
requested logical IDs. Physical-ID deletion is reserved for GC manifests and
does not add a workspace filter because physical IDs are already authoritative
opaque identifiers.

The distance mapping is cosine similarity. Qdrant returns similarity scores
directly; the adapter clamps them to the current `[-1, 1]` domain contract.

## Migration and rebuild flow

The migration CLI constructs explicit source and target identities. It first
validates Chroma collection metadata and Qdrant target compatibility, then
scrolls Chroma in bounded batches and uses idempotent Qdrant upserts. A dry run
performs validation and counts without writing. Progress is restart-safe because
the physical point ID is stable.

The copy path never re-embeds. If identity metadata is absent or incompatible,
the CLI exits without target mutation and tells the operator to use the existing
admin/source reindex workflow. That workflow is the authoritative rebuild path
for old indexes because it reparses source bytes and regenerates embeddings with
the configured model.

Runtime backend selection is a separate configuration change made only after
the migration report is accepted. The migration tool never edits `.env`.

## Parser cache data flow

```text
load source -> resolve parser -> key(source ID + hash + parser identity + workspace)
            -> cache hit: decode ParsedDocument tuple
            -> cache miss: parser.parse -> validate/encode -> Redis SET
            -> current chunker -> PreparedSourceSnapshot
```

Only parser output is cached. Chunking runs on every prepare operation and is
therefore still controlled by the current chunk policy. A versioned JSON codec
owns serialization; pickle is not used. Values larger than the configured limit
are skipped.

## Retrieval cache data flow and invalidation

`MixedRetriever` calculates a key from workspace, normalized question, mode,
effective retrieval settings, embedding/keyword model identities, cache schema,
and the current workspace index version. Cached values use a versioned JSON
codec for the full `MixedRetrievalResult` domain structure. Results with
degraded diagnostics are not written because the degradation can represent a
transient model, vector route, or SQL failure.

The authoritative workspace index version is persisted in SQLite and advanced
only after a source generation becomes active (including tombstone publication).
The version is included in every retrieval key. This avoids key scans and, more
importantly, prevents stale Redis entries from becoming readable after Redis was
temporarily unavailable during an update. Old keys expire naturally by TTL.

Index publication and version advancement are coordinated in the repository
transaction that changes active visibility. Cache invalidation therefore does
not depend on a successful Redis command. Redis remains fail-open without
weakening retrieval consistency.

## Configuration

New settings are grouped rather than spread across workflows:

- `VECTOR_STORE_BACKEND=chroma|qdrant` (default `chroma`)
- Qdrant URL, API key, timeout, and optional local test location
- `REDIS_CACHE_ENABLED=false` by default
- Redis URL and socket timeout
- parser/retrieval TTL seconds
- parser/retrieval maximum entry bytes
- cache schema versions

Secrets are redacted from errors and representations. Settings validation does
not contact external services.

## Capacity policy

Application-side limits reject oversized individual entries. Total Redis
capacity is an operator concern and is documented as a required bounded
`maxmemory` configuration with an eviction policy suitable for disposable
cache keys. The application does not call Redis `CONFIG SET`, because a Redis
deployment can be shared and infrastructure policy is outside its ownership.

## Compatibility and rollback

- Chroma remains the default, so upgrading code does not migrate data or require
  Qdrant/Redis.
- Selecting Qdrant with missing or incompatible settings fails during
  composition before traffic is served.
- Redis failures degrade to uncached execution.
- Rollback from Qdrant is a configuration change back to Chroma while the old
  Chroma data is retained.
- Migration and cache code never delete Chroma collections or source files.

## External evidence

Qdrant collection-level metadata was added in Qdrant 1.16.0 after
qdrant/qdrant#3957 and qdrant/qdrant#7123. The implementation targets that
public API rather than a sentinel point or duplicated identity payload on every
record.
