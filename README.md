# AnyRAG

Local RAG development service with a React inspection console.

## Backend

```powershell
uv sync --frozen
$env:PYTHONPATH = "src"
uv run alembic upgrade head
uv run python -m backend.main
```

Open `http://127.0.0.1:8000/docs` for the API documentation. The backend is API-only and does not serve the frontend build.

## Frontend development

```powershell
cd src/frontend
pnpm install --frozen-lockfile
pnpm dev
```

Open `http://127.0.0.1:5173`. Vite proxies `/api` to the local backend on port 8000. This console can upload, index, inspect, rebuild, and delete Markdown, text-based PDF, and UTF-8 CSV documents. It also displays sensitive local invocation content; do not expose it to a network.

Document limits are format-specific: Markdown is capped at 2 MiB, PDF at 50 MiB / 500 pages / 20 MiB extracted UTF-8 text, and CSV at 20 MiB / 100,000 data rows / 256 columns / 64 KiB per cell. Scanned PDFs require OCR and are rejected by the local text-only parser; mixed PDFs index extractable text and report skipped pages as diagnostics.

## Optional storage backends

Chroma remains the default vector backend. Qdrant is available as an explicit
alternative and requires Qdrant server 1.16 or newer. Configure `QDRANT_URL`,
then validate compatible Chroma collections without writing Qdrant:

```powershell
$env:PYTHONPATH = "src"
uv run python -m backend.vector_store.migration --dry-run
```

Run the same command without `--dry-run` to copy compatible vectors in bounded,
restart-safe batches. The tool refuses collections whose embedding model,
dimension, metric, vector kind, or schema version differs. Rebuild those old
indexes through the existing `/api/admin/rebuild` source reindex flow. Only set
`VECTOR_STORE_BACKEND=qdrant` after migration verification; changing it back to
`chroma` is the rollback.

Redis parser and retrieval-candidate caches are optional and disabled by
default. When enabled, Redis failures are cache misses and do not fail parsing
or retrieval. Set a bounded Redis `maxmemory` and an eviction policy for the
deployment; AnyRAG enforces TTL and per-entry byte limits but does not mutate
shared Redis server configuration. Final LLM answers are never cached.

AnyRAG is licensed under AGPL-3.0-only. PDF parsing uses PyMuPDF under its AGPL-3.0 or commercial dual-license terms; see `THIRD_PARTY_NOTICES.md` before closed-source or commercial deployment.

## Checks

```powershell
uv run ruff check .
uv run mypy src
uv run pytest

cd src/frontend
pnpm format:check
pnpm lint
pnpm typecheck
pnpm test --run
pnpm build
```

### Explicit live provider smoke tests

The default `uv run pytest` command never executes provider smoke tests or reads
provider credentials. Live tests require both a pytest flag and an environment
gate, and use only fixed non-sensitive smoke prompts:

```powershell
$env:RUN_LIVE_SMOKE_TESTS = "true"
# Export real LLM_*, EMBEDDING_*, and COHERE_* values in this shell.
uv run pytest -m live --run-live
```

Running `uv run pytest -m live` without `--run-live`, leaving the gate disabled,
or omitting a required provider variable fails with an explicit prerequisite
message. Live calls may consume provider quota and are never part of CI/default
verification.
