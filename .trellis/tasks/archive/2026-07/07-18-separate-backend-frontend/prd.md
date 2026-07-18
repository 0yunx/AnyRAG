# Separate backend from frontend hosting

## Goal

Keep the FastAPI service on port 8000 API-only so backend URLs never render the
React application. The React development application remains available only
through the Vite server on port 5173.

## Background

- `src/backend/api/app.py:320` currently detects `src/frontend/dist`, mounts its
  assets, and returns `index.html` from a catch-all GET route.
- As a result, backend paths such as `/documents` and `/` render the frontend
  whenever a frontend build exists.
- The document collection API is `GET /api/documents`; the frontend already
  calls this route and Vite proxies `/api` to the backend during development.

## Requirements

- Remove frontend static-asset mounting and SPA fallback routing from FastAPI.
- Preserve all existing API routes and response contracts, including
  `GET /api/documents`.
- Unknown backend routes, including `/` and `/documents`, must use FastAPI's
  normal JSON 404 response rather than return HTML.
- Keep the React/Vite development workflow on `http://127.0.0.1:5173`.
- Update user-facing startup documentation so it no longer claims FastAPI
  serves a production frontend build.
- Add regression coverage for the API-only boundary.

## Acceptance Criteria

- [x] With `src/frontend/dist` present, `GET /` returns 404 and does not return
      the frontend HTML.
- [x] `GET /documents` and another unknown route return 404 JSON responses.
- [x] `GET /api/documents` continues to execute the document API handler.
- [x] FastAPI no longer mounts `/assets` or imports frontend response/static
      serving helpers.
- [x] README startup instructions describe separate backend and frontend ports.
- [x] Relevant backend tests, lint, and type checks pass.

## Out Of Scope

- Changing API endpoint names or frontend API calls.
- Adding production deployment infrastructure or a separate static web server.
- Changing document query, upload, indexing, or deletion behavior.
