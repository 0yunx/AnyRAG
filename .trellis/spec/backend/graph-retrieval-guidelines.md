# Graph-Aware Retrieval Guidelines

## Scenario: SQL-authoritative one-hop graph retrieval

### 1. Scope / Trigger

Use this contract when changing `retrievers/`, graph query projections in
`persistence/`, asynchronous vector subset search, structured RAG context, or
graph diagnostics in the answer API. The behavior adapts LightRAG's useful
node-to-edge, edge-to-node, and graph-related chunk selection ideas, but
LightRAG remains a read-only reference and is never a runtime dependency.

### 2. Signatures

```python
async def graph_neighborhood(
    *, entity_ids: Sequence[str] = (), relation_ids: Sequence[str] = ()
) -> GraphNeighborhood: ...

async def search_subset(
    *, query_embedding: Sequence[float], workspace_id: str,
    record_ids: Sequence[str], top_k: int
) -> Sequence[VectorSearchResult]: ...

async def retrieve(
    *, question: str,
    mode: Literal["direct", "entity", "relation", "mix"] = "mix",
) -> MixedRetrievalResult: ...
```

`MixedRetrievalResult` carries authoritative chunk contexts plus ordered
`RetrievedGraphEntity` and `RetrievedGraphRelation` values. Each retained
chunk may carry `GraphMatch` values with route, kind, logical ID, origin,
expansion parent, and the originating vector score.

### 3. Contracts

- SQL owns active generations, evidence, graph records, and `VectorPointer`
  validation. Chroma is derived and rebuildable.
- `direct` remains chunk-only. `entity` expands entity → incident relation;
  `relation` expands relation → endpoint entity; `mix` runs all three routes.
  Expansion stops after one hop.
- Restricted chunk-vector selection reuses the already computed question
  embedding and filters by both `workspace_id` and `logical_id`. It never
  calls an embedding provider.
- Round-robin fusion never adds scores from different vector spaces. Route
  vector scores and chunk-selection scores remain separate.
- The sparse relevance algorithm is selected by `HYBRID_SPARSE_BACKEND`
  (`bge_m3` default, or `bm25`) when `HYBRID_SPARSE_ENABLED=true`. The
  `bge_m3` backend emits a learned-sparse lexical-weights vector into the
  Qdrant v2 sparse index and requires `EMBEDDING_BACKEND=local_bge_m3`. The
  `bm25` backend scores raw `ChunkRecord.text` with application-side Okapi
  BM25 over jieba (+ whole-token latin identifiers) and works with
  `openai_compatible` embeddings; it never touches the Qdrant sparse index.
  Both backends surface `VectorSearchResult` consumed by rank-based RRF; raw
  BM25 scores are diagnostic only and never added to dense cosine scores.
  If jieba is unavailable the `bm25` route degrades to dense-only with a
  `direct_bm25_tokenizer_unavailable` reason instead of failing startup.
- The final prompt uses JSON-lines for non-empty Entities, Relations, and
  Sources sections. Returned sources remain chunk-only and contain only
  chunks retained by the final prompt budget.
- When `GRAPH_AWARE_RETRIEVAL_ENABLED=false`, graph routes use their legacy
  evidence-to-chunk mapping and the prompt remains the original Sources-only
  shape.
- Only `composition.py` reads the environment. The settings are:
  `GRAPH_AWARE_RETRIEVAL_ENABLED` (default `true`),
  `GRAPH_RELATED_CHUNK_SELECTION` (`VECTOR|WEIGHT`, default `VECTOR`),
  `GRAPH_ENTITY_CONTEXT_MAX_TOKENS` (default `2000`), and
  `GRAPH_RELATION_CONTEXT_MAX_TOKENS` (default `3000`).
  `HYBRID_SPARSE_ENABLED` (default `true`) and `HYBRID_SPARSE_BACKEND`
  (`bge_m3` default, or `bm25`) also belong to `composition.py` only.

### 4. Validation & Error Matrix

| Condition | `mix` | Explicit `entity` / `relation` |
| --- | --- | --- |
| optional graph vector route unavailable | omit route; sanitized reason | typed route-unavailable failure |
| seed vector has no active graph row | skip and report inconsistency; omit route if none remain | continue when another seed is usable; otherwise fail |
| neighborhood SQL load fails | direct/healthy routes continue | typed route-unavailable failure |
| restricted chunk subset fails | deterministic `WEIGHT` fallback + reason | same fallback + reason |
| stale Chroma physical record | SQL pointer validation rejects it and expands the candidate window | same |
| active source chunk is absent | skip and report | fail only when no authoritative context remains |
| invalid selection/config budget | startup `RagConfigurationError` | startup `RagConfigurationError` |

Failures expose exception categories only. Query-time retrieval never mutates
generations, evidence, pointers, or vector records.

### 5. Good / Base / Bad Cases

- Good: overlapping direct/entity/relation evidence produces one chunk with
  every retrieval path and graph match, followed by one final rerank.
- Base: `direct` or the disabled kill switch produces the historical
  Sources-only prompt and no graph context DTO.
- Bad: reading Chroma metadata as authoritative evidence, recursively
  traversing expanded records, recomputing the question embedding, or adding
  entity/relation/chunk cosine scores together.

### 6. Tests Required

- Migration-backed repository tests cover active evidence, workspace and
  generation isolation, degree/weight ordering, missing seeds, and one-hop
  bounds.
- Vector adapter tests assert the `$and` workspace/logical-ID filter, empty
  subset short-circuit, dimension validation, and stale-pointer refill.
- Retriever tests cover all four modes, overlap/provenance, deterministic
  weighted fallback, subset failure, graph failure degradation, one embedding
  batch, and kill-switch parity.
- Budget/workflow tests parse every graph JSON-line, enforce independent and
  total caps, verify unused graph allowance flows to chunks, and prove returned
  sources are budget-included chunks only.
- API tests assert additive graph fields, 2000-character description bounds,
  old payload compatibility, and absence of physical IDs/provider details.

### 7. Wrong vs Correct

Wrong:

```python
# Re-embeds and trusts graph source IDs copied into Chroma metadata.
hits = await embedding.embed_texts(texts=[question])
chunk_ids = json.loads(entity_hit.metadata["source_ids"])
```

Correct:

```python
# Reuse the request embedding, then validate every result through SQL pointers.
hits = await search_active_vectors(
    store=chunk_store,
    repository=repository,
    kind="chunk",
    query_embedding=question_embedding,
    workspace_id=repository.workspace_id,
    record_ids=authoritative_evidence_chunk_ids,
    top_k=candidate_top_k,
)
```
