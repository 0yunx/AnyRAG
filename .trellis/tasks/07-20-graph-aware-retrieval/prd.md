# Graph-aware retrieval expansion

## Goal

Improve AnyRAG's entity/relation retrieval using the useful behavioral ideas observed in
the local LightRAG reference, while preserving AnyRAG's SQL-authoritative, generation-safe
indexing and its existing API contracts. The result should retrieve more graph-relevant
evidence without making LightRAG a runtime dependency or copying its orchestration code.

## Background

- AnyRAG currently owns three independent cosine vector routes: `chunk`, `entity`, and
  `relation`; `relation` is the undirected graph edge, not a fourth vector kind
  (`src/backend/workflows/graph_indexing.py:118-120`, `src/backend/vector_store/contracts.py:9`).
- AnyRAG's entity/relation hits currently resolve directly through SQL evidence mappings to
  active source chunks (`src/backend/retrievers/mixed_retriever.py:155-168`), then fuse routes
  round-robin and rerank the chunk contexts (`src/backend/retrievers/graph_retrieval.py:126-153`,
  `src/backend/workflows/mixed_answer.py:44-56`).
- LightRAG's local/entity branch expands matched nodes into adjacent edges and ranks them by
  graph degree/weight (`D:/Program Files/test/LightRAG/lightrag/operate.py:5240-5353`); its
  global/relation branch expands edges into endpoint nodes
  (`D:/Program Files/test/LightRAG/lightrag/operate.py:5515-5604`).
- LightRAG selects graph-related chunks with deduplication, occurrence counts, weighted
  polling, or query-vector similarity (`D:/Program Files/test/LightRAG/lightrag/operate.py:5356-5512`,
  `D:/Program Files/test/LightRAG/lightrag/operate.py:5607-5807`).
- The previous AnyRAG graph-vector task explicitly made SQL the source of truth and LightRAG
  a read-only behavioral reference; that boundary remains mandatory.

## Requirements

### R1. Preserve authoritative storage and compatibility

- Keep SQL authoritative for active chunks, entities, relations, evidence, generations, and
  vector pointers. Chroma remains rebuildable and must continue to pass active-pointer and
  workspace validation.
- Do not modify `D:/Program Files/test/LightRAG` or import `lightrag` at runtime.
- Preserve existing request fields and the `direct|entity|relation|mix` retrieval-mode contract.
  Do not add `local`, `global`, or `hybrid` aliases in this task.
- Enhance the existing mode semantics as follows: `entity` adds entity-to-neighbor-relation
  expansion, `relation` adds relation-to-endpoint-entity expansion, and `mix` runs the direct
  route plus both graph-aware routes.
- Enable graph expansion and structured graph prompting by default for `entity`, `relation`,
  and `mix`. Add one server-side kill switch that restores the current direct source-chunk
  mapping and chunk-only prompt without changing client requests. `direct` remains unchanged.

### R2. Add graph-aware expansion behind AnyRAG-owned contracts

- An entity hit may retrieve its active neighboring relations and relation metadata in batch,
  with deterministic deduplication and graph rank/weight ordering.
- A relation hit may retrieve its two endpoint entities in batch.
- Expansion is strictly one hop in this task: entity → incident relations and relation → endpoint
  entities. Do not recursively traverse expanded records.
- Missing/stale graph records must produce typed degradation or an explicit route failure,
  never silently publish invalid source text.
- Expansion must retain the original vector-hit score and identify whether each entity/relation
  came from vector search or graph expansion.

### R3. Improve graph-related chunk selection

- Resolve complete active source chunk IDs from SQL evidence.
- Deduplicate overlapping entity/relation chunk IDs while retaining provenance and occurrence
  counts.
- Support a deterministic weighted strategy and an optional query-vector strategy; any new
  strategy must reuse the precomputed question embedding and must not issue duplicate embedding
  calls. Restricted query-vector selection is the default; weighted polling is the automatic
  fallback and remains configurable.

### R4. Preserve provenance through fusion and answer construction

- Continue round-robin fusion without adding incomparable scores across vector spaces.
- Keep retrieval paths, matched logical IDs, route scores, graph-expansion provenance, and
  degradation reasons available to diagnostics.
- Include graph-expanded entities and relations as structured final LLM context. Entity context
  contains the stable identity, display name, type, description, rank/provenance, and only fields
  needed by answer synthesis. Relation context contains its stable identity, canonical endpoints,
  description, keywords, weight/rank, and provenance.
- Returned `sources` remain chunk-only and must be limited to chunks actually included in the
  final prompt. Structured graph context must not create synthetic source entries.

### R5. Context and reranker behavior

- Add separate bounded intermediate budgets for graph entities and relations, allocate the
  remaining input budget to chunks, then recount and enforce the complete server-owned prompt
  budget.
- Keep one final rerank over the fused chunk candidates, with the current remote/local/
  unreranked fallback and explicit report status.

### R6. Testing and observability

- Add deterministic unit tests for node-to-edge and edge-to-endpoint expansion, stale/missing
  graph data, overlap deduplication, weighted/vector chunk selection, provenance, and budget
  behavior.
- Add workflow-level tests proving old active generations remain queryable when expansion or
  derived vector work fails.
- Record which LightRAG functions informed an adapted behavior in task notes or review context.
- Expose expanded entity/relation data and provenance through additive API diagnostics. Do not
  add or redesign frontend graph panels in this task; existing frontend retrieval controls must
  continue to work unchanged.

## Acceptance Criteria

- [ ] Existing `direct` retrieval behavior and existing clients remain compatible.
- [ ] Default configuration enables graph-aware behavior; disabling the server kill switch
      restores the previous graph-route mapping and chunk-only prompt behavior.
- [ ] Entity and relation retrieval can expose graph-expanded metadata while still returning
      authoritative active chunks.
- [ ] Additive API diagnostics expose the bounded entity/relation context and its provenance;
      existing response fields retain their current meaning.
- [ ] A query with overlapping direct/entity/relation evidence returns one chunk with all
      applicable paths, logical IDs, route scores, and expansion provenance.
- [ ] Graph-related chunk selection is deterministic, bounded, and does not recompute a query
      embedding.
- [ ] Entity/relation intermediate budgets and the final server-owned input budget are enforced;
      only included chunks appear in sources.
- [ ] Remote/local/unreranked reranker fallback behavior remains explicit and tested.
- [ ] Missing graph rows, stale vector pointers, and derived-store failures degrade or fail via
      typed AnyRAG errors without changing the active generation.
- [ ] Backend tests, lint/type checks, and the relevant migration/contract checks pass.
- [ ] No runtime import, file modification, or copied orchestration module from LightRAG exists.

## Out of scope

- Replacing AnyRAG's SQL/Chroma publication protocol with LightRAG storage semantics.
- Adding BM25, fuzzy alias resolution, directed-edge schema, automatic model downloads, or a
  new vector database backend.
- Adding a minimum rerank-score threshold or changing the existing reranker provider/fallback
  policy.
- Adding frontend graph-context panels or new frontend retrieval controls.
- Copying full LightRAG query/index modules or reproducing its directory structure.
