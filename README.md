# AnyRAG

Local RAG development service with a React inspection console.

## Backend

```powershell
uv sync --frozen
uv run alembic upgrade head
$env:PYTHONPATH = "src"
uv run uvicorn main:app --host 127.0.0.1 --port 8000
```

The production frontend build is served by FastAPI when `src/frontend/dist` exists.

## Frontend development

```powershell
cd src/frontend
pnpm install --frozen-lockfile
pnpm dev
```

Open `http://127.0.0.1:5173`. Vite proxies `/api` to the local backend. This console can upload and delete Markdown documents and display sensitive local invocation content; do not expose it to a network.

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
