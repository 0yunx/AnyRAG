# AnyRAG

Local RAG development service with a React inspection console.

## Backend

```powershell
uv sync --frozen
$env:PYTHONPATH = "src"
uv run alembic upgrade head
uv run uvicorn main:app --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000/docs` for the API documentation. The backend is API-only and does not serve the frontend build.

## Frontend development

```powershell
cd src/frontend
pnpm install --frozen-lockfile
pnpm dev
```

Open `http://127.0.0.1:5173`. Vite proxies `/api` to the local backend on port 8000. This console can upload and delete Markdown documents and display sensitive local invocation content; do not expose it to a network.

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
