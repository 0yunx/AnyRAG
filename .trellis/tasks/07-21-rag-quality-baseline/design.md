# Design: RAG retrieval quality baseline

## Scope and boundaries

This task adds one project-owned retrieval workflow, an additive debug API, bounded context diagnostics, and a versioned evaluation harness. It does not change persisted document/vector identity, introduce a new vector database, or add a new retrieval strategy.

Layer ownership remains:

- `retrievers/` performs bounded vector/graph retrieval and preserves raw route rank, score, fusion, and dedup provenance.
- `rerankers/` returns selected candidate order plus a safe status report; it does not build API DTOs.
- `workflows/` owns the explicit retrieve -> rerank -> budget sequence and answer synthesis consumes that result.
- `api/` validates request bounds and projects framework-neutral DTOs. It never calls Chroma, SQL, Ragas, or provider SDKs directly.
- `evaluation/` loads gold data, invokes a retrieval/answer client, computes deterministic metrics, optionally invokes Ragas, and writes comparison artifacts.
- `composition.py` remains the only runtime settings/dependency boundary.

The three deliverables stay in one task because their contracts are sequential: the evaluation runner consumes the independent retrieval result, and that result is not final until context budgeting identifies which reranked candidates were actually used.

## Runtime data flow

```text
POST /rag/retrieve
  -> validate question/final top-k/candidate top-k/max input tokens
  -> RetrieveRagWorkflow.retrieve
       -> MixedRetriever.retrieve(candidate_top_k)
            -> active vector results per route (raw score + route rank)
            -> route fusion by chunk_id (dedup provenance + fused rank)
       -> FallbackReranker.rerank(final top-k)
            -> post-rerank rank or not-selected
       -> ContextBudgeter.build(max input tokens)
            -> used candidates + budget-excluded candidates
       -> RagRetrievalResult (no answer-model call)
  -> bounded FastAPI response

POST /rag/ask
  -> same RetrieveRagWorkflow.retrieve
  -> no_match when no budgeted context
  -> answer generator receives the already-budgeted prompt
  -> existing RagAnswer and citations
```

`MixedAnswerWorkflow` will depend on the new retrieval workflow plus the existing generator. It must not repeat retrieval, rerank, or budgeting. The legacy LlamaIndex workflow remains compatible; the production mixed composition exposes the new retrieval service used by the endpoint.

## Framework-neutral contracts

Add immutable values in `core/contracts.py` (names may be adjusted only to match local naming conventions):

```python
@dataclass(frozen=True)
class VectorRecallItem:
    route: Literal["direct", "entity", "relation"]
    record_kind: Literal["chunk", "entity", "relation"]
    record_id: str
    rank: int
    score: float
    source_chunk_ids: tuple[str, ...]

@dataclass(frozen=True)
class RetrievalCandidate:
    document_id: str
    chunk_id: str
    source_path: str
    start_offset: int
    end_offset: int
    excerpt: str
    pre_rerank_rank: int
    post_rerank_rank: int | None
    rank_change: int | None
    duplicate_occurrences: int
    retrieval_paths: tuple[str, ...]
    route_scores: Mapping[str, float]
    included_in_context: bool
    exclusion_reason: Literal["rerank_not_selected", "context_budget"] | None

@dataclass(frozen=True)
class ContextBudgetReport:
    server_max_input_tokens: int
    requested_max_input_tokens: int
    reserved_answer_tokens: int
    available_prompt_tokens: int
    used_input_tokens: int

@dataclass(frozen=True)
class RagRetrievalResult:
    status: Literal["matched", "no_match"]
    vector_recall: tuple[VectorRecallItem, ...]
    candidates: tuple[RetrievalCandidate, ...]
    prompt: str
    used_contexts: tuple[RetrievedContext, ...]
    retrieval: RetrievalReport
    reranker: RerankerReport
    budget: ContextBudgetReport
```

The prompt and full used context remain internal. FastAPI projects only bounded excerpts and safe metadata. `rank_change = pre_rerank_rank - post_rerank_rank`; positive means the candidate moved up. A candidate not selected by rerank has no post rank/change. Raw ranks are one-based within each vector route; pre-rerank rank is one-based after fusion and dedup.

## Retrieval and dedup observability

`MixedRetriever` currently discards per-route candidate lists after fusion. Extend its result with immutable diagnostic values rather than re-querying storage. Each active vector result records its route, stable logical record ID, raw score, route rank, and resolved source chunk IDs. Physical vector IDs, embeddings, SQL keys, and stale inactive records are never returned.

Fusion continues to avoid adding scores from incomparable spaces. The fused chunk candidate records:

- first fused position;
- every route that produced it;
- best score within each route;
- the count of pre-fusion occurrences merged into the same `chunk_id`;
- stable logical IDs/graph matches already retained by the current retriever.

The response shows all fused candidates admitted by the requested candidate limit, including candidates later omitted by rerank or budget. This is required to distinguish poor recall, poor rerank, and context truncation.

## Request limits and configuration

Extend the shared query options with optional `candidate_top_k` and `max_input_tokens`. Existing callers retain defaults.

The retrieve request uses:

- `question`: 1..4,000 characters (existing contract);
- `similarity_top_k`: final rerank count, 1..50 and no greater than effective candidate count;
- `candidate_top_k`: optional, positive and no greater than the server's configured retrieval/rerank candidate ceiling;
- `retrieval_mode`: existing `direct|entity|relation|mix`;
- `max_input_tokens`: optional positive value no greater than the fixed server maximum and large enough to leave the configured answer reserve.

The effective candidate ceiling is the smallest applicable configured retrieval and rerank limit. Client input can reduce but never raise server-owned limits. Validation failures use the existing 422 envelope; provider/retrieval failures keep existing typed mappings and must not become `no_match`.

## Context budget semantics

`ContextBudgeter` already owns tokenizer-based prompt sizing. Extend `BudgetedPrompt` with the requested/server/reserved values and the identities of reranked contexts excluded only because of budget. The complete serialized prompt is recounted after truncation; `used_input_tokens` must never exceed the effective maximum.

Candidate status is derived once:

1. absent from reranker output -> `rerank_not_selected`;
2. present after rerank but absent from `BudgetedPrompt.contexts` -> `context_budget`;
3. present in `BudgetedPrompt.contexts` -> `included_in_context=true`.

The answer workflow cites only category 3. The debug response returns at most 500 characters per candidate and never returns the full prompt.

## API contract

Add `POST /api/rag/retrieve` and the root alias `POST /rag/retrieve`. Both return the same typed response:

- `status` (`matched` or `no_match`);
- effective request limits;
- `vector_recall` grouped by route through explicit route fields;
- fused candidates with raw route scores, before/after ranks, rank delta, source offsets, dedup count, and context inclusion state;
- existing retrieval/reranker degradation reports;
- context budget totals.

The endpoint does not invoke the answer generator. Existing `/rag/ask` fields and status semantics remain unchanged. `AppServices.retrieve_rag` may be optional for isolated legacy tests, but production composition must provide it; an unavailable injected service maps safely instead of constructing dependencies in the router.

## Evaluation dataset

Add a checked-in `evals/` tree:

```text
evals/
  corpus/                 # small Markdown fixture corpus
  datasets/rag-v1.jsonl  # fixed ordered gold cases
  baselines/              # deliberately saved metric summaries
  README.md               # metric definitions and commands
```

Each JSONL row contains a stable case ID, question, retrieval mode, expected no-result flag, reference answer, and zero or more gold evidence spans (`source_path`, `start_offset`, `end_offset`). Source paths are repository-relative. Dataset loading rejects duplicate IDs, missing corpus files, invalid offsets, overlapping/empty malformed spans, blank questions, and inconsistent no-result/reference fields.

The fixture set contains at least ten cases, including at least two unanswerable cases and cases whose evidence crosses headings/nearby distractor sections. Exact chunk IDs may be recorded in run output but never stored as the only gold label.

## Deterministic metrics

A retrieved chunk hits a gold span when paths match and half-open intervals overlap:

```text
retrieved.start < gold.end AND gold.start < retrieved.end
```

For answerable cases:

- `Recall@K`: macro average of `hit gold spans in top K / total gold spans`;
- `MRR`: macro average reciprocal rank of the first retrieved candidate overlapping any gold span;
- deterministic citation correctness: `gold-overlapping returned citations / all returned citations`, with an answered case returning no citation scored as 0.

Across all cases:

- no-result rate: `retrievals with zero used contexts / all cases`;
- no-result accuracy is also emitted as a diagnostic so the raw rate cannot be misread when the dataset contains expected unanswerable questions.

K values default to 1, 3, and 5 and are written into every result. Empty denominators are reported as `null` with counts, never silently converted to a perfect score. Per-case outcomes and aggregate numerators/denominators are saved so results remain auditable.

## Two evaluation tiers

The checked-in offline tier uses deterministic retrieval/answer fixtures over the repository corpus to test dataset validation, source-span matching, metrics, comparison, and report stability without credentials or network. It proves the harness, not provider quality.

The authoritative quality tier is explicit opt-in. It calls the running local AnyRAG `/rag/retrieve` and `/rag/ask` endpoints against a prepared fixed or real indexed corpus, records endpoint/config identities, computes the same deterministic metrics, and optionally runs Ragas. This tier is what compares chunking, embedding, and rerank changes.

The runner writes one JSON result with dataset version/hash, timestamp, git revision/dirty flag, chunking policy, embedding identity, retrieval mode/limits, reranker identity/status, tokenizer/budget settings, per-case results, aggregates, and optional Ragas scores. Secrets, base URL credentials, full provider responses, and full documents are excluded.

Comparison accepts a baseline result and current result only when dataset version/hash and metric schema match. It reports each metric as improved/regressed/unchanged plus absolute delta. Version one reports regressions but returns success; threshold-based CI failure is explicitly deferred.

## Ragas integration

Pin `ragas==0.4.3` in a separate `evaluation` optional dependency. Ragas 0.4.3 declares Python `>=3.9`, but its unconditional legacy VertexAI import fails with modern LangChain 1.x (upstream issues #2741, #2745, and #2753). The adapter applies the narrow non-Vertex compatibility behavior proposed by upstream PR #2769 before importing Ragas; it is covered by an import smoke test and can be deleted when a fixed release ships. All sample/metric conversion remains in the same adapter.

The adapter converts answerable live cases to Ragas `SingleTurnSample` values using question, bounded retrieved contexts, generated response, and reference answer. It records LLM context precision with reference and faithfulness as auxiliary metrics. The evaluator uses an explicitly configured OpenAI-compatible client/model; it never falls back to Ragas' implicit default OpenAI client. Ragas execution requires an explicit CLI flag and is never part of default pytest. Failures are surfaced as an evaluation failure or per-metric error, never replaced with deterministic scores.

## CLI and artifacts

Provide a module command equivalent to:

```powershell
# Offline harness regression, no provider/network.
$env:PYTHONPATH="src"; uv run python -m backend.evaluation run --fixture --dataset evals/datasets/rag-v1.jsonl

# Actual local retrieval baseline.
$env:PYTHONPATH="src"; uv run --extra evaluation python -m backend.evaluation run --base-url http://127.0.0.1:8000 --dataset evals/datasets/rag-v1.jsonl --output evals/results/current.json

# Explicit semantic evaluation and comparison.
$env:PYTHONPATH="src"; uv run --extra evaluation python -m backend.evaluation run --base-url http://127.0.0.1:8000 --ragas --baseline evals/baselines/provider-v1.json
```

Timestamped/local result files are ignored by default. Baselines enter version control only through an explicit `--save-baseline` action and contain no document bodies or credentials.

## Failure, compatibility, and rollback

| Condition | Required behavior |
| --- | --- |
| blank/oversized question or invalid limit | API 422 using existing validation envelope |
| final top-k exceeds effective candidate count | stable candidate-limit error |
| vector/embedding required route fails | typed retrieval failure; never `no_match` |
| reranker degrades | existing fallback order and safe report; candidate order remains observable |
| budget removes every reranked chunk | retrieval `no_match`; candidates explain `context_budget` |
| malformed dataset/baseline mismatch | CLI non-zero with safe actionable message |
| Ragas missing without `--ragas` | deterministic evaluator remains usable |
| Ragas missing or evaluator provider fails with `--ragas` | explicit evaluation failure, no fabricated score |

The API is additive. Existing answer request/response DTOs retain defaults. No SQL migration or Chroma rebuild is required. Rollback removes the new route/evaluation package and restores direct construction in `MixedAnswerWorkflow`; persisted data remains compatible.

## Verification design

- Retriever tests lock raw per-route ranks/scores, fusion order, dedup counts, active-source filtering, and candidate limits.
- Reranker/workflow tests lock post-rank mapping, rank deltas, fallback status, and one execution of each stage.
- Budget tests lock requested/effective totals, exact exclusion reasons, full recount, and no overflow.
- API tests prove both aliases, no generator call, 500-character excerpts, boundaries, safe failure mapping, and existing ask compatibility.
- Evaluation tests lock JSONL validation, half-open span overlap, Recall@K/MRR/no-result/citation formulas, null denominators, result comparison, and no-network defaults.
- Ragas adapter tests use fake metrics/LLM clients; one explicit opt-in smoke can validate the pinned package without provider access.
- Full verification runs ruff, mypy, default pytest, Alembic head, and existing frontend checks because API schemas are consumed by the frontend client even though no UI is added.

## External evidence

Ragas is maintained at https://github.com/vibrantlabsai/ragas (about 14.9k Stars, 1.5k forks, Apache-2.0, active and non-archived at research time). Version 0.4.3 declares Python `>=3.9`; `SingleTurnSample` supports retrieved/reference contexts and responses, while context precision and faithfulness require an evaluator model. Current open upstream issues document that 0.4.3 imports a VertexAI module removed from modern `langchain-community`. AnyRAG rejects a LangChain downgrade and isolates the equivalent optional-import workaround from PR #2769 in its Ragas adapter until an upstream patch is released.
