# AnyRAG

Local RAG development service with a React inspection console.

## Backend

```powershell
uv sync --extra local-embedding
$env:PYTHONPATH = "src"
uv run python -m backend.embeddings.local_bge_m3 install
uv run alembic upgrade head
uv run python -m backend.main
```

The installer publishes the pinned `BAAI/bge-m3` revision below
`.venv/models/bge-m3`; a second run validates the existing files and exits
without downloading again. Normal startup never downloads model assets. The
Windows resolves Torch from PyTorch's official CUDA 13.2 wheel index. The
default CUDA profile requires a compatible NVIDIA driver and runs exactly one
Uvicorn worker; use explicit CPU/FP32 settings only for offline development.

Open `http://127.0.0.1:8000/docs` for the API documentation. The backend is API-only and does not serve the frontend build.

## Frontend development

```powershell
cd src/frontend
pnpm install --frozen-lockfile
pnpm dev
```

Open `http://127.0.0.1:5173`. Vite proxies `/api` to the local backend on port 8000. This console can upload, index, inspect, rebuild, and delete Markdown, text-based PDF, and UTF-8 CSV documents. It also displays sensitive local invocation content; do not expose it to a network.

Document limits are format-specific: Markdown is capped at 2 MiB, PDF at 50 MiB / 500 pages / 20 MiB extracted UTF-8 text, and CSV at 20 MiB / 100,000 data rows / 256 columns / 64 KiB per cell. Scanned PDFs require OCR and are rejected by the local text-only parser; mixed PDFs index extractable text and report skipped pages as diagnostics.

## Qdrant and vector-profile migration

Local BGE-M3 uses Qdrant v2: Chunk points store named Dense and learned Sparse
vectors, while Entity and Relation points store named Dense vectors. Run a
Qdrant 1.18.x server matching the pinned client minor version; no Qdrant source
checkout is required:

```powershell
docker run -d --name anyrag-qdrant `
  -p 6333:6333 -p 6334:6334 `
  -v anyrag_qdrant_data:/qdrant/storage `
  qdrant/qdrant:v1.18.0
```

For a local unsecured server, set `QDRANT_URL=http://127.0.0.1:6333` and leave
`QDRANT_API_KEY` blank. A remote Qdrant deployment supplies its own API key.
If the machine defines a global HTTP proxy, include `localhost,127.0.0.1` in
`NO_PROXY` so local Qdrant traffic is not sent through that proxy.
Application startup validates/creates isolated v2 collections but never starts
the corpus rebuild. Use the Operations page or the authorized
`/api/admin/vector-profile` status/start/commit/rollback endpoints. The start
action captures the SQL v1 baseline and closes RAG/document writes; commit opens
v2 only after the reindex, counts, and evaluation gate pass.

Rollback restores the captured SQL pointers and active generations but keeps
reads closed. Then apply the complete `openai_compatible + v1` block from
[.env.example](.env.example) and restart. Existing v1 Qdrant collections are
never modified or deleted by the v2 migration.

Chroma remains a dense-only v1 rollback/source adapter. The legacy bounded
copy validator is still available when needed:

```powershell
$env:PYTHONPATH = "src"
uv run python -m backend.vector_store.migration --dry-run
```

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
