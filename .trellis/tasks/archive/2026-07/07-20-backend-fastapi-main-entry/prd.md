# Add backend FastAPI main entry

## Goal

Provide an executable backend entry point inside `src/backend` so developers can
start the existing FastAPI application directly without referencing the temporary
repository-root scaffold.

## Background

- The FastAPI application factory is `backend.api.app.create_app`.
- The repository-root `main.py` is documented as a temporary ASGI scaffold.
- Local backend development uses `127.0.0.1:8000`.

## Requirements

- Add `src/backend/main.py` with an importable FastAPI `app`.
- Add a typed `main()` function that starts the app through Uvicorn on
  `127.0.0.1:8000`.
- Make `uv run python -m backend.main` invoke `main()`.
- Reuse the existing application factory; do not duplicate application setup or routes.
- Keep the existing repository-root ASGI entry compatible.

## Acceptance Criteria

- [x] Importing `backend.main` exposes the existing FastAPI application.
- [x] Calling `backend.main.main()` invokes Uvicorn with the backend application,
  host `127.0.0.1`, and port `8000`.
- [x] `uv run python -m backend.main` is a valid direct backend startup command.
- [x] Relevant lint, type-check, and automated tests pass.

## Out of Scope

- Changing routes, lifespan behavior, environment configuration, or frontend startup.
- Adding configurable host/port CLI parsing.
