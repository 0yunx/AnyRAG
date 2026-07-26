# Backend Quality Guidelines

## Required practices

- Keep FastAPI, LlamaIndex, LangChain, ChromaDB, and provider SDKs behind their owning module boundary.
- Read secrets/endpoints from .env; add a checked-in .env.example only with the first configuration module.
- Use explicit types at public/API boundaries and Pydantic validation for requests.
- Add or update pytest coverage for every behavior change. Mock networked/paid provider APIs.
- Test the Markdown-only MVP rule and the standard API error response.

## Review checklist

- Is a source transformed through loader → parser → preprocess → chunker → embedding → vector store without bypassing validation?
- Does API code avoid provider, ChromaDB, and database client details?
- Can a retrieved vector be traced to its source document?
- Are failures safe and consistently shaped?
- Are secrets and raw document content absent from logs/tests?
- Are dependencies necessary for this MVP?

## Forbidden

Direct ChromaDB calls from routers/agents, scattered provider conditionals, silent fallback from failed embedding to empty results, arbitrary client-supplied local paths, and default tests that call external APIs.

No lint/type/test commands exist yet. The first backend feature must add them to pyproject.toml and run them; do not claim passing checks that do not exist.

## Scenario: Executable FastAPI entry point and runtime composition imports

### 1. Scope / Trigger

Use this contract when adding or changing the local backend process entry point,
or when a lifespan dependency is constructed inside `backend.composition`.

### 2. Signatures

```python
# src/backend/main.py
app: FastAPI
def main() -> None: ...
```

The documented local command is `uv run python -m backend.main` after
`PYTHONPATH=src` has been set.

### 3. Contracts

- `backend.main.app` is created through `backend.api.app.create_app`; entry points
  never duplicate routes, lifespan setup, or infrastructure construction.
- `main()` starts Uvicorn on `127.0.0.1:8000`.
- Every symbol instantiated at runtime by a composition function must have a
  runtime import in that function or module. A matching import under
  `if TYPE_CHECKING:` is only for static analysis and does not bind the name at runtime.

### 4. Validation & Error Matrix

| Condition | Required result |
| --- | --- |
| entry module imported | exposes a `FastAPI` application without starting a server |
| entry module executed | starts Uvicorn on `127.0.0.1:8000` |
| lifespan runtime symbol missing | fail the quality gate; do not accept type-check success alone |
| valid local configuration | startup completes and `GET /health` returns HTTP 200 |

### 5. Good / Base / Bad Cases

- Good: `python -m backend.main` starts the factory-created app and `/health` responds.
- Base: importing `backend.main` for an ASGI server exposes `app` without calling `main()`.
- Bad: duplicate `create_app` logic in the entry point, or rely on a `TYPE_CHECKING`
  import for a class instantiated during lifespan startup.

### 6. Tests Required

- Unit-test that `backend.main.app` is a `FastAPI` application.
- Monkeypatch `uvicorn.run` and assert the exact app, host, and port passed by `main()`.
- Run a local startup smoke check through lifespan and assert `GET /health` returns 200.

### 7. Wrong vs Correct

```python
# Wrong: GraphGcRunner does not exist at runtime.
if TYPE_CHECKING:
    from backend.workflows.gc_runtime import GraphGcRunner

def build_graph_dependencies(...):
    return GraphGcRunner(...)

# Correct: import the runtime dependency where the composition graph is built.
def build_graph_dependencies(...):
    from backend.workflows.gc_runtime import GraphGcRunner

    return GraphGcRunner(...)
```

## Scenario: Crash recovery matrix and opt-in live smoke tests

### 1. Scope / Trigger

Use this contract when testing generation publication, recovery, GC fencing,
collection loss, or a real provider integration. These tests cross SQL/vector
boundaries and must distinguish deterministic offline verification from paid
network smoke checks.

### 2. Signatures

```powershell
# Default: offline; live tests are collected but skipped.
uv run pytest

# Explicit live provider smoke run.
$env:RUN_LIVE_SMOKE_TESTS = "true"
uv run pytest -m live --run-live
```

`tests/conftest.py` owns the `--run-live` option and `live` marker policy.
Failure injection uses the existing `AsyncGraphRepository` and
`AsyncVectorStore` seams; production code must not read a test-only crash flag.

### 3. Contracts

- A crash matrix first commits a baseline generation in a migrated temporary
  SQLite database, injects one failure, closes the repository, opens a new
  repository, runs recovery, and checks SQL state plus active pointers.
- Exercise SQL begin/chunk/stage/transition/publish, embedding, all three vector
  upsert/flush/readback paths, lease loss, cancellation, and post-commit crash.
- Failed or abandoned work reaches `FAILED` while the baseline remains active.
  A crash after the publish transaction observes the new `COMMITTED` version;
  it must never roll back only part of the pointer transaction.
- Stale physical records are allowed in the vector copy but SQL pointer
  validation must exclude them and expand the candidate window.
- Default tests never call `load_dotenv`, read provider credentials, or access
  the network. Live tests require both `--run-live` and the exact environment
  gate `RUN_LIVE_SMOKE_TESTS=true`.
- Live prompts are fixed, non-sensitive strings. Missing/placeholder provider
  variables fail before client construction with the missing variable names.

### 4. Validation & Error Matrix

| Condition | Required result |
| --- | --- |
| normal boundary exception before publish | generation `FAILED`; old pointers unchanged |
| process crash in `PREPARING`/`VECTOR_WRITTEN` | restart recovery marks `FAILED` |
| crash after atomic publish | new generation remains `COMMITTED` |
| stale document/GC lease | fenced SQL mutation rejected |
| optional entity/relation collection loss in `mix` | structured degradation; healthy routes continue |
| direct collection loss | typed retrieval failure, never silent no-match |
| `pytest -m live` without `--run-live` | usage error with prerequisite message |
| `--run-live` with disabled gate or missing env | fail before network with clear message |

### 5. Good / Base / Bad Cases

- Good: partial vectors exist after an injected failure, but a restarted SQL
  repository returns only the baseline chunk and unchanged active pointers.
- Base: default pytest reports live tests skipped and all offline tests pass
  using temporary databases and deterministic fakes.
- Bad: monkeypatch a global provider, reuse one repository instance as a
  “restart,” inspect only method-call order, or let default tests read `.env`.

### 6. Tests Required

- Parameterize named failure points and assert terminal generation state,
  active generation ID, complete pointer mapping, and authoritative chunk text.
- Cover lease replacement, GC retry/backoff, stale GC leader rejection,
  workspace isolation, cancellation recovery, stale pointer refill, collection
  loss, and safe admin recovery errors.
- Run ruff, mypy, full default pytest, Alembic head, and the frontend quality
  commands. Verify the disabled live command separately without credentials.

### 7. Wrong vs Correct

Wrong: raise an ordinary exception in a fake and assert only that
`mark_generation_failed` was called on the same in-memory object.

Correct: use migrated SQL, a shared derived-vector fake, a `BaseException` for
process loss, close/reopen the repository, run recovery, and assert the exact
query-visible state. Keep live verification behind the documented double gate.

## Scenario: Versioned retrieval evaluation baseline

### 1. Scope / Trigger

Use whenever chunking, embedding, reranking, retrieval limits, or citation
projection changes.

### 2. Signatures

```powershell
$env:PYTHONPATH="src"
uv run python -m backend.evaluation run --fixture --dataset evals/datasets/rag-v1.jsonl
uv run --extra evaluation python -m backend.evaluation run --base-url http://127.0.0.1:8000 --dataset evals/datasets/rag-v1.jsonl
```

### 3. Contracts

- Gold labels use repository-relative source spans, not exact chunk IDs.
  Markdown uses half-open interval overlap; PDF and CSV use one-based page or
  physical-row intersection. A multi-span retrieval candidate stays one rank.
- Deterministic output always includes Recall@1/3/5, MRR, no-result rate and
  accuracy, citation correctness, numerator/denominator, dataset hash, and
  metric schema version.
- Ragas is optional and explicit-only. Pin `ragas==0.4.3` behind the evaluation
  extra; isolate its current VertexAI import regression in the adapter and never
  let it replace deterministic metrics.
- Baseline comparison reports improved/regressed/unchanged (no-result rate is
  labeled increased/decreased) and does not fail version-one CI.
- The historical Markdown `ingest_p95_ms` remains the comparison metric.
  Representative PDF/CSV parse plus shared-Chunker P95 values are recorded
  separately under `format_ingest_p95_ms`.

### 4. Validation & Error Matrix

| Condition | Required result |
| --- | --- |
| duplicate/blank case or malformed source span | non-zero evaluation error |
| dataset or metric schema mismatch | reject baseline comparison |
| missing Ragas without `--ragas` | deterministic run still succeeds |
| Ragas/provider failure with `--ragas` | explicit evaluation failure; no fabricated score |
| default pytest | no paid provider/network calls; live tests remain skipped |

### 5. Good / Base / Bad Cases

- Good: a fixed dataset and result hash show a metric delta after a retrieval change.
- Base: offline fixtures validate harness formulas without claiming provider quality.
- Bad: rewrite gold chunk IDs after every chunker change, mix Ragas scores into
  Recall/MRR, or commit secrets/full documents in result artifacts.

### 6. Tests Required

- Validate fixed JSONL ordering, source offsets, page/row provenance overlap,
  metric formulas, empty denominators, baseline comparison, PDF/CSV format P95,
  and Ragas import compatibility.
- Run full `ruff`, mypy, offline pytest, and fixture evaluation before commit.

### 7. Wrong vs Correct

Wrong: compare answers by subjective reading or store only a single aggregate score.

Correct: save per-case source spans and aggregate counts, then compare the same
dataset/metric schema across runs.
