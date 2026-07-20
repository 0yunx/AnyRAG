# Implementation plan: Graph-aware retrieval expansion

## Preconditions

- Keep `D:/Program Files/test/LightRAG` read-only and use it only for behavioral comparison.
- Preserve the user's existing untracked draw.io files; they are outside this implementation.
- Before code edits, load `trellis-before-dev` and the backend retrieval/storage/API specs.
- Do not start this checklist until the planning artifacts pass validation and the user approves
  `task.py start`.

## Ordered checklist

### 1. Configuration and public contracts

- [ ] Add graph-aware enablement, chunk-selection policy, and entity/relation token caps to the
      immutable settings owned by `src/backend/composition.py`.
- [ ] Validate defaults and invalid combinations; add safe examples to `.env.example`.
- [ ] Add framework-neutral graph match/context DTOs and additive `RagAnswer`/`RagSource` fields
      in `src/backend/core/contracts.py`.
- [ ] Add configuration and DTO unit coverage before changing retrieval behavior.

Validation:

```powershell
uv run pytest tests/backend/test_composition.py tests/backend/api/test_app.py -q
uv run mypy src/backend/core src/backend/composition.py
```

Rollback point: contracts are additive and graph-aware behavior is not wired yet.

### 2. SQL one-hop neighborhood projection

- [ ] Add immutable active entity/relation/neighborhood projections in
      `src/backend/persistence/graph_repository.py`.
- [ ] Implement one bounded workspace-scoped batch query for seed entities, seed relations,
      active evidence visibility, incident relations, endpoint entities, degree, and missing IDs.
- [ ] Preserve input seed order and deterministic expansion ordering; do not recurse.
- [ ] Add migrated-SQLite tests for visibility, ordering, workspace isolation, missing rows,
      tombstones, and inactive generations.

Validation:

```powershell
uv run pytest tests/backend/persistence/test_graph_repository.py -q
uv run mypy src/backend/persistence/graph_repository.py
```

Rollback point: new repository methods are unused and require no migration.

### 3. Restricted vector subset search

- [ ] Extend `AsyncVectorStore` with precomputed-embedding subset search.
- [ ] Implement Chroma workspace/logical-ID filtering without exposing stored embeddings.
- [ ] Extend active-vector search/refill to support a subset while retaining SQL pointer checks.
- [ ] Update deterministic fakes and tests for empty subsets, filters, active refill, dimension
      validation, and typed failures.

Validation:

```powershell
uv run pytest tests/backend/vector_store/test_async_chroma.py tests/backend/retrievers/test_graph_retrieval.py -q
uv run mypy src/backend/vector_store src/backend/retrievers/graph_retrieval.py
```

Rollback point: ordinary `search` remains unchanged; subset search is not yet called by runtime.

### 4. Graph expansion and graph-related chunk selection

- [ ] Add retrieved entity/relation and graph-match values to `mixed_retriever.py` and
      `graph_retrieval.py`.
- [ ] Implement entity seed → incident relation and relation seed → endpoint entity expansion.
- [ ] Resolve complete evidence mappings from SQL and compute distinct-record occurrence counts.
- [ ] Implement default restricted-vector selection and deterministic weighted polling fallback.
- [ ] Merge graph match provenance during route and chunk deduplication without adding scores
      from different spaces.
- [ ] Preserve exact legacy behavior behind the graph-aware kill switch and preserve `direct`.
- [ ] Cover modes, one-hop bounds, overlap, deterministic ordering, missing records, subset
      fallback, optional-route degradation, and one embedding batch.

Validation:

```powershell
uv run pytest tests/backend/retrievers/test_graph_retrieval.py tests/backend/retrievers/test_mixed_retriever.py -q
uv run mypy src/backend/retrievers
```

Rollback point: set `GRAPH_AWARE_RETRIEVAL_ENABLED=false` to restore runtime behavior.

### 5. Structured graph prompt and token budgets

- [ ] Extend `ContextBudgeter` to serialize bounded entity/relation JSON-lines plus sources.
- [ ] Truncate descriptions before serialization and return exactly included graph/chunk values.
- [ ] Allocate actual unused graph budget to chunks and enforce a complete final recount.
- [ ] Update `MixedAnswerWorkflow` to rerank once, budget graph/chunks, synthesize, and project
      chunk-only sources with graph-match diagnostics.
- [ ] Add budget tests for empty sections, oversized descriptions, caps, leftover transfer,
      recount removal order, kill-switch chunk-only parity, and used-source filtering.

Validation:

```powershell
uv run pytest tests/backend/workflows/test_context_budget.py tests/backend/workflows/test_rag_answer.py tests/backend/workflows/test_graph_workflows.py -q
uv run mypy src/backend/workflows
```

Rollback point: the kill switch prevents structured graph prompt construction.

### 6. Additive API diagnostics

- [ ] Add Pydantic graph-match/entity/relation/context response models in
      `src/backend/api/app.py`.
- [ ] Project only budget-included graph data, bound descriptions/excerpts, and exclude physical
      IDs, absolute paths, provider details, and exceptions.
- [ ] Prove old request/response behavior remains valid and no frontend file needs modification.

Validation:

```powershell
uv run pytest tests/backend/api/test_app.py tests/backend/agents/test_rag_agent.py -q
uv run mypy src/backend/api src/backend/agents
```

Rollback point: optional response fields can be removed without data migration.

### 7. Cross-layer integration and failure matrix

- [ ] Wire typed settings and dependencies only in composition.
- [ ] Add a workflow integration test from query embeddings through SQL graph expansion, subset
      vector selection, fusion, rerank, prompt budgeting, and API projection.
- [ ] Add query-time failure tests proving graph/subset failures do not mutate active generations
      or pointers and that `mix` versus explicit-mode degradation matches the design matrix.
- [ ] Search for duplicated graph payload casting, environment reads outside composition, direct
      Chroma imports outside `vector_store/`, and accidental `lightrag` imports.

Validation:

```powershell
uv run pytest tests/backend/retrievers tests/backend/workflows tests/backend/api -q
rg -n "os\.getenv|load_dotenv" src/backend --glob "!composition.py"
rg -n "import chromadb|from chromadb" src/backend --glob "!vector_store/**"
rg -n "import lightrag|from lightrag" src tests
```

Rollback point: disable the feature flag; no persisted format has changed.

### 8. Full quality gate, documentation, and review

- [ ] Update the application configuration contract and relevant backend retrieval/storage specs
      with the final executable behavior.
- [ ] Run the PRD acceptance matrix against implementation and record any intentional deviation.
- [ ] Run the full offline quality gate and ensure live-provider tests remain opt-in/skipped.
- [ ] Inspect the final diff for unrelated refactors, copied LightRAG code, secret/path exposure,
      and changes to the user's draw.io artifacts.

Validation:

```powershell
uv run ruff check .
uv run mypy src
uv run pytest
uv run alembic upgrade head
npm --prefix src/frontend run lint
npm --prefix src/frontend run typecheck
npm --prefix src/frontend test
npm --prefix src/frontend run build
```

Final rollback: set `GRAPH_AWARE_RETRIEVAL_ENABLED=false`; if code rollback is required, no SQL
or Chroma migration reversal is needed.

## Review gates

- Gate A after steps 1-3: contracts and storage seams are additive and independently tested.
- Gate B after step 4: graph expansion and candidate selection meet deterministic/provenance
  contracts before prompt behavior changes.
- Gate C after steps 5-7: cross-layer DTOs, budgets, fallback, and API compatibility are proven.
- Gate D after step 8: full Trellis quality check and spec update pass before commit/archive.
