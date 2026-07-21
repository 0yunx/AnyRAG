# Implementation plan: RAG retrieval quality baseline

## Preconditions

- Do not start implementation until the user reviews `prd.md`, `design.md`, and this checklist and the task is moved from `planning` to `in_progress`.
- Before code edits, load `trellis-before-dev` and the backend directory, LlamaIndex, API, configuration, logging, and quality specifications.
- Preserve existing `/rag/ask` and Agent behavior; keep default tests offline and credential-free.
- Do not delete generated result directories in bulk. This project forbids recursive/batch deletion.

## Ordered checklist

### 1. Public retrieval contracts and bounded options

- [x] Extend `QueryOptions` with optional candidate and input-budget limits while preserving defaults.
- [x] Add framework-neutral vector recall, candidate rank/dedup, budget, and retrieval result DTOs.
- [x] Define one-based rank and positive-is-improvement delta semantics in tests.
- [x] Add composition-visible server ceilings without reading environment values in workflows or routers.

Validation:

```powershell
uv run pytest tests/backend/test_composition.py tests/backend/core -q
uv run mypy src/backend/core src/backend/composition.py
```

Rollback point: additive contracts are not yet used by runtime.

### 2. Preserve raw recall and dedup diagnostics

- [x] Extend route search results to retain active raw vector rank, score, stable record identity, and source chunk mappings.
- [x] Extend fusion bookkeeping with pre-rerank rank, occurrence count, and per-route ranks without adding incomparable scores.
- [x] Allow a request to reduce `candidate_top_k` below the configured ceiling.
- [x] Cover direct/entity/relation/mix, cross-route duplicates, repeated logical evidence, missing inactive chunks, deterministic order, and candidate bounds.

Validation:

```powershell
uv run pytest tests/backend/retrievers/test_graph_retrieval.py tests/backend/retrievers/test_mixed_retriever.py -q
uv run mypy src/backend/retrievers
```

Rollback point: existing answer workflow can still consume the unchanged context sequence.

### 3. Build the independent retrieval workflow

- [x] Add `workflows/retrieve_rag.py` with the explicit retrieve -> rerank -> budget sequence.
- [x] Map post-rerank positions by stable chunk ID and classify every fused candidate as used, rerank-not-selected, or budget-excluded.
- [x] Extend `BudgetedPrompt` with effective budget diagnostics and budget-excluded chunk identities.
- [x] Ensure `RagRetrievalError`/reranker degradation/no-match semantics remain distinct.
- [x] Add unit tests proving one call per stage, rank deltas, fallbacks, empty results, and full token recount.

Validation:

```powershell
uv run pytest tests/backend/workflows/test_context_budget.py tests/backend/workflows/test_retrieve_rag.py -q
uv run mypy src/backend/workflows
```

Rollback point: new workflow is independently tested but not wired into answer/API.

### 4. Make answer synthesis consume retrieval output

- [x] Refactor `MixedAnswerWorkflow` to depend on the retrieval workflow and generator only.
- [x] Reuse the budgeted prompt and used contexts without a second retrieval/rerank/budget pass.
- [x] Preserve exact `answered`/`no_match`, citation excerpt, graph context, degradation, and Agent contracts.
- [x] Wire both services from composition; leave legacy/fake AppServices construction compatible where appropriate.

Validation:

```powershell
uv run pytest tests/backend/workflows/test_mixed_answer.py tests/backend/workflows/test_rag_answer.py tests/backend/agents/test_rag_agent.py -q
uv run mypy src/backend/workflows src/backend/agents src/backend/composition.py
```

Rollback point: revert workflow injection only; no persistence change exists.

### 5. Add the bounded retrieval debug API

- [x] Add request/response Pydantic models and `POST /api/rag/retrieve` plus `/rag/retrieve` alias.
- [x] Validate question, final top-k, candidate top-k, and max input tokens against injected ceilings.
- [x] Project raw recall, pre/post ranks, rank delta, source offsets, route scores, dedup count, exclusion reason, reranker/retrieval reports, and budget totals.
- [x] Limit every candidate excerpt to 500 characters and exclude prompt/full chunk/provider/physical IDs.
- [x] Test both aliases, no generator call, all boundaries, no-match, degradation, standard errors, and existing ask response compatibility.

Validation:

```powershell
uv run pytest tests/backend/api/test_app.py tests/backend/workflows/test_retrieve_rag.py -q
uv run mypy src/backend/api
```

Rollback point: remove the additive route while answer continues using the independent workflow.

### 6. Add dataset schema and deterministic metrics

- [x] Add the checked-in Markdown corpus and at least ten ordered JSONL cases with source spans and unanswerable samples.
- [x] Implement strict dataset/hash validation and half-open source-span overlap.
- [x] Implement Recall@1/3/5, MRR, no-result rate/accuracy, deterministic citation correctness, counts, and null-denominator behavior.
- [x] Implement versioned JSON result serialization and compatible-baseline delta classification.
- [x] Add table-driven tests with hand-calculated metrics and improved/regressed/unchanged comparisons.

Validation:

```powershell
uv run pytest tests/backend/evaluation/test_dataset.py tests/backend/evaluation/test_metrics.py tests/backend/evaluation/test_compare.py -q
uv run mypy src/backend/evaluation
```

Rollback point: evaluation package remains disconnected from production dependencies.

### 7. Add offline and local-API evaluation runners

- [x] Add the no-network fixture runner that locks harness behavior over the repository corpus.
- [x] Add a local HTTP client adapter for `/rag/retrieve` and `/rag/ask`, with explicit timeout and safe errors.
- [x] Record dataset/config/git identities and per-case diagnostics without document bodies or secrets.
- [x] Add result output/baseline commands and ignore ordinary timestamped result files while allowing deliberate baselines.
- [x] Document corpus preparation, commands, meaning of each tier, and why offline fixture scores do not measure provider quality.

Validation:

```powershell
$env:PYTHONPATH="src"; uv run python -m backend.evaluation run --fixture --dataset evals/datasets/rag-v1.jsonl
uv run pytest tests/backend/evaluation/test_runner.py tests/backend/evaluation/test_cli.py -q
```

Rollback point: local API remains unchanged; remove only the CLI/evaluation package.

### 8. Integrate pinned Ragas as an explicit optional tier

- [x] Add `ragas==0.4.3` to an `evaluation` optional dependency and update `uv.lock`; isolate and smoke-test the upstream PR #2769-equivalent optional VertexAI import compatibility until a fixed release ships.
- [x] Isolate Ragas imports/conversion in one adapter using current non-deprecated metric APIs where available.
- [x] Run context precision with reference and faithfulness for answerable cases using the modern per-metric API and an explicitly configured OpenAI-compatible evaluator.
- [x] Refuse implicit provider defaults; record evaluator model identity and surface metric/provider failures.
- [x] Test the adapter with fakes; the dedicated import smoke is offline and default tests never call a provider/network.

Validation:

```powershell
uv sync --extra evaluation
uv run --extra evaluation pytest tests/backend/evaluation/test_ragas_adapter.py -q
uv run pytest -q
```

Rollback point: remove the optional dependency/adapter; deterministic metrics remain fully usable.

### 9. Baseline run, documentation, and full quality gate

- [x] Run the fixture evaluation and save the first deliberate offline baseline with dataset and metric schema hashes.
- [x] Update `.env.example`/configuration docs only for new evaluator settings actually required by implementation (none required; the explicit Ragas path reuses validated LLM settings).
- [x] Update backend API, LlamaIndex/retrieval, and quality specs with the final executable contracts.
- [x] Trace query -> raw recall -> fusion/dedup -> rerank -> budget -> answer/API -> evaluation result and reconcile every PRD acceptance item.
- [x] Inspect the diff for raw content/path/secret leakage, duplicate provider calls, direct Chroma access in API/evaluation, and unrelated refactors.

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
$env:PYTHONPATH="src"; uv run python -m backend.evaluation run --fixture --dataset evals/datasets/rag-v1.jsonl
```

Final rollback: no SQL/Chroma migration exists. Remove the additive endpoint/evaluation modules and restore direct retrieval construction in the answer workflow; indexed data remains valid.

## Review gates

- Gate A after steps 1-3: one authoritative retrieval result exposes all ranks, dedup, and budget decisions.
- Gate B after steps 4-5: answer and API share the workflow with compatibility and no duplicate generation/retrieval calls.
- Gate C after steps 6-8: deterministic metrics, comparison, live adapter, and Ragas optionality are proven offline.
- Gate D after step 9: full Trellis quality check, spec update, baseline artifact, and final diff review pass before commit/archive.
