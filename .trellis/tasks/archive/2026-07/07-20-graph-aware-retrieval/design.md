# Design: Graph-aware retrieval expansion

## Scope and boundaries

This task changes the graph query path, not graph indexing identity or publication. Existing
`chunk`, `entity`, and `relation` collections, logical IDs, generation publication, active vector
pointers, tombstones, and GC remain authoritative and unchanged.

Layer ownership remains:

- `persistence/` loads active graph records and evidence-backed one-hop neighborhoods from SQL.
- `vector_store/` performs Chroma subset search behind the project protocol.
- `retrievers/` owns graph expansion, graph-related chunk selection, route fusion, and provenance.
- `workflows/` owns structured prompt projection, token budgets, reranking, and answer DTOs.
- `api/` validates/projects typed values only; it never queries SQL or Chroma.
- `composition.py` is the only environment/configuration boundary.

LightRAG remains read-only behavioral evidence. The adapted behaviors are node-to-edge expansion
(`operate.py:_get_node_data` / `_find_most_related_edges_from_entities`), edge-to-node expansion
(`_get_edge_data` / `_find_most_related_entities_from_relationships`), graph-related chunk
selection, and unified reranking. No LightRAG module is imported or copied.

## End-to-end data flow

```text
question
  -> keyword extraction
  -> one batched embedding request (question, low keywords, high keywords)
  -> independent active-pointer-validated vector searches
  -> SQL one-hop neighborhood load
       entity seed -> incident active relations
       relation seed -> active endpoint entities
  -> complete SQL evidence mappings
  -> per-route graph-related chunk candidate set
  -> restricted chunk-vector search using the existing question embedding
       failure -> deterministic weighted polling fallback
  -> direct/entity/relation round-robin fusion with provenance
  -> one remote/local/unreranked chunk rerank
  -> entity budget, relation budget, remaining chunk budget, final recount
  -> structured graph context + authoritative chunks -> answer model
  -> additive graph diagnostics + chunk-only used sources
```

When `GRAPH_AWARE_RETRIEVAL_ENABLED=false`, non-direct routes execute the current vector-hit to
`source_chunk_ids` behavior, return no structured graph context, and use the existing chunk-only
prompt. `direct` never enters graph expansion regardless of the switch.

## Persistence contracts

Add immutable repository projections rather than exposing ORM rows:

```python
@dataclass(frozen=True)
class ActiveGraphEntity:
    entity_id: str
    normalized_name: str
    display_name: str
    entity_type: str | None
    description: str
    degree: int

@dataclass(frozen=True)
class ActiveGraphRelation:
    relation_id: str
    canonical_source: str
    canonical_target: str
    keywords: tuple[str, ...]
    description: str
    weight: int
    endpoint_degree: int

@dataclass(frozen=True)
class GraphNeighborhood:
    seed_entities: tuple[ActiveGraphEntity, ...]
    seed_relations: tuple[ActiveGraphRelation, ...]
    incident_relations: Mapping[str, tuple[ActiveGraphRelation, ...]]
    endpoint_entities: Mapping[str, tuple[ActiveGraphEntity, ...]]
    missing_entity_ids: tuple[str, ...]
    missing_relation_ids: tuple[str, ...]
```

`AsyncGraphRepository.graph_neighborhood(entity_ids, relation_ids)` performs bounded batch SQL.
Visibility uses the same workspace, active document-generation, non-tombstone, and active
evidence rules as `source_chunk_ids`; a current-looking row without active evidence is not
returned as prompt context. Entity degree is the count of active incident relations. Relation
`endpoint_degree` is the sum of its two endpoint degrees. Existing evidence tables remain the
complete many-to-many source mapping, so no migration or JSON source list is introduced.

Seed output order follows input vector-hit order. Incident relations are deterministic by:

1. earliest seed entity rank;
2. endpoint degree descending;
3. relation weight descending;
4. relation logical ID ascending.

Endpoint entities follow seed relation order, source before target, then logical ID for ties.
Expansion stops after these one-hop results. Per-kind output is capped by the existing server
retrieval candidate limit.

## Vector subset-search contract

Extend `AsyncVectorStore` with a project-owned operation equivalent to:

```python
async def search_subset(
    *, query_embedding: Sequence[float], workspace_id: str,
    record_ids: Sequence[str], top_k: int
) -> Sequence[VectorSearchResult]: ...
```

The Chroma adapter uses an `$and` filter for `workspace_id` and `logical_id in record_ids`,
passes the precomputed question embedding, and never calls an embedding provider. Empty IDs
return immediately. Result validation remains identical to ordinary search.

`search_active_vectors` accepts an optional logical-ID subset and preserves adaptive
oversampling/refill after SQL active-physical-ID validation. Stale physical revisions therefore
cannot consume graph-related top-k. No embedding values leave `vector_store/`.

## Retriever contracts and provenance

Add retriever-level immutable values:

```python
GraphOrigin = Literal["vector", "expanded"]

@dataclass(frozen=True)
class GraphMatch:
    route: Literal["entity", "relation"]
    kind: Literal["entity", "relation"]
    logical_id: str
    origin: GraphOrigin
    expanded_from: str | None
    vector_score: float | None

@dataclass(frozen=True)
class RetrievedGraphEntity: ...
@dataclass(frozen=True)
class RetrievedGraphRelation: ...
```

`MixedRetrievalResult` carries chunk contexts plus ordered entity and relation contexts.
`RouteCandidate`/`FusedCandidate` retain `GraphMatch` values. Existing `route_scores` continue
to mean the best originating route-vector score for that chunk; query-to-chunk subset similarity
is recorded separately as `selection_score` and is never added to entity/relation scores.

For the entity route:

1. retain active vector-hit entities as `origin=vector`;
2. add incident relations as `origin=expanded`, pointing to the seed entity;
3. collect evidence chunks from both retained entities and relations.

For the relation route:

1. retain active vector-hit relations as `origin=vector`;
2. add endpoint entities as `origin=expanded`, pointing to the seed relation;
3. collect evidence chunks from both retained relations and entities.

Duplicate graph records merge origins and `expanded_from` IDs deterministically. A chunk's
occurrence count is the number of distinct retained graph records whose active evidence includes
that chunk, not the number of duplicate SQL rows.

## Graph-related chunk selection

The default `VECTOR` policy calls restricted chunk subset search with the already-computed
question embedding. It requests at most the existing per-route candidate top-k and then applies
active-pointer validation/refill.

If subset search is unavailable, the route remains usable and records a sanitized degradation
reason before selecting via `WEIGHT`. The project-owned weighted polling algorithm:

1. keeps graph source buckets ordered by seed/expansion rank;
2. orders chunks inside each bucket by occurrence count descending, then chunk ID;
3. assigns a descending linear quota by bucket position;
4. polls buckets in order, deduplicating globally, until the route cap is reached;
5. fills any remaining slots from the same deterministic bucket order.

`WEIGHT` can be selected explicitly. It performs no vector lookup. A repository/graph-expansion
failure still follows existing route semantics: `mix` may degrade an optional entity/relation
route while keeping direct healthy; explicit `entity` or `relation` mode raises a typed route
unavailable error. Missing individual seed graph rows are reported as degraded inconsistency and
skipped; they never become an empty-success explanation.

## Structured prompt and budgets

Extend `ContextBudgeter.build` to accept ordered graph entities and relations. It emits stable
JSON-lines under `Entities`, `Relations`, and `Sources` sections. Only synthesis-relevant fields
are serialized. Description truncation happens before JSON serialization so no malformed JSON
fragment can enter the prompt.

Budget order is:

1. count question and fixed prompt overhead;
2. include entities up to `GRAPH_ENTITY_CONTEXT_MAX_TOKENS`;
3. include relations up to `GRAPH_RELATION_CONTEXT_MAX_TOKENS`;
4. allocate the remaining server-owned budget to reranked chunks;
5. recount the complete prompt and remove trailing chunks, then relations, then entities if a
   tokenizer boundary discrepancy remains.

Unused entity/relation allowance flows to chunks. `BudgetedPrompt` returns exactly the graph
items and chunks included after the final recount. `MixedAnswerWorkflow` builds public response
data only from those included values. The answer model therefore receives structured graph facts,
while `RagSource` remains authoritative chunk provenance.

## Public and API contracts

Add framework-neutral response DTOs in `core/contracts.py`:

- `GraphMatchReport` for per-source graph provenance;
- `GraphEntityContext` and `GraphRelationContext` for included structured prompt items;
- `GraphContextReport` containing the included entities and relations;
- optional `RagAnswer.graph_context` and default-empty `RagSource.graph_matches`.

FastAPI adds matching Pydantic response models and an optional `graph_context` field. Existing
fields keep their meaning and defaults, so old request payloads and clients remain valid. API
descriptions/excerpts are safely bounded and contain no physical vector ID, database key,
absolute path, provider payload, or raw exception. No frontend files change.

## Configuration

Add validated immutable graph-query settings in `composition.py` and document them in
`.env.example` plus the application configuration contract:

| Setting | Default | Contract |
| --- | --- | --- |
| `GRAPH_AWARE_RETRIEVAL_ENABLED` | `true` | one kill switch for expansion + structured graph prompting |
| `GRAPH_RELATED_CHUNK_SELECTION` | `VECTOR` | `VECTOR` or `WEIGHT` |
| `GRAPH_ENTITY_CONTEXT_MAX_TOKENS` | `2000` | positive, below total input budget |
| `GRAPH_RELATION_CONTEXT_MAX_TOKENS` | `3000` | positive, combined graph caps below total input budget |

The existing `RETRIEVAL_CANDIDATE_TOP_K` and `RETRIEVAL_CANDIDATE_CAP` bound graph records,
subset search, and route candidates. Workflows and retrievers receive typed settings; they never
read environment variables.

## Failure and degradation matrix

| Condition | `mix` | explicit graph mode |
| --- | --- | --- |
| keyword branch unavailable | existing direct fallback + reason | typed unavailable when requested route has no keywords |
| optional entity/relation collection unavailable | drop that route + reason | typed route unavailable |
| individual vector seed missing from SQL graph | skip record + inconsistency reason | continue if usable records remain; otherwise typed unavailable |
| neighborhood SQL failure | drop affected optional route + reason | typed route unavailable |
| chunk subset vector search failure | weighted fallback + reason | weighted fallback + reason |
| active source chunk absent | skip it; retain diagnostic reason | typed unavailable only when no authoritative context remains |
| reranker failure | current remote -> local -> unreranked report | same |

All reasons expose sanitized exception class/category only. Query-time failures do not mutate
generations, pointers, evidence, or vector contents.

## Compatibility, rollout, and rollback

- Default-on behavior changes ranking and prompt contents for `entity`, `relation`, and `mix`.
- `direct` output and request semantics remain unchanged.
- Disabling `GRAPH_AWARE_RETRIEVAL_ENABLED` restores the old graph-route mapping and chunk-only
  prompt without a reindex or migration.
- No SQL migration, collection rebuild, or provider download is required.
- Rollback can revert retriever/workflow/API code after disabling the flag; persisted data remains
  compatible because no storage schema changes are made.

## Test design

- Repository tests use migrated temporary SQLite and cover workspace isolation, active-generation
  visibility, one-hop neighborhoods, degrees/weights, ordering, missing seeds, and no recursion.
- Vector adapter tests prove subset filters, precomputed embedding use, stale-pointer refill, empty
  candidates, and typed failures.
- Retriever tests cover all four modes, kill-switch parity, entity/relation expansion, overlap,
  graph provenance, vector/weighted policies, deterministic fallback, route degradation, and no
  duplicate embedding call.
- Budget/workflow tests cover structured serialization, description truncation, independent caps,
  unused-budget transfer, total recount, chunk-only used sources, and reranker ordering.
- API/composition tests cover additive fields, old payload compatibility, safe bounds, defaults,
  invalid settings, and no frontend dependency.
- Full checks follow project policy: ruff, mypy, default offline pytest, Alembic head validation,
  and existing frontend checks because the API DTO surface is additive even though UI code is not
  changed.

## Trade-offs

- One-hop expansion misses distant graph connections but keeps behavior explainable and bounded.
- Restricted subset search adds one vector-store query per graph route, but avoids provider calls
  and gives question-specific ordering inside graph evidence.
- Structured graph context consumes tokens that could hold chunks; independent caps and unused
  allowance transfer prevent graph metadata from monopolizing the prompt.
- Keeping SQL evidence joins authoritative is more expensive than reading Chroma metadata, but it
  preserves deletion/version correctness and complete provenance.
