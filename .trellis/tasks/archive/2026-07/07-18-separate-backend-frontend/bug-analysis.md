# Bug Analysis: Backend routes rendered the frontend SPA

## 1. Root Cause Category

- **Category**: B/D - Cross-layer contract and test coverage gap
- **Specific cause**: FastAPI mounted the frontend build and used a catch-all GET
  route. Any non-`/api` path that missed an API handler returned `index.html`, so
  a wrong backend URL could look like a successful browser response.

## 2. Why The Behavior Persisted

- The backend and frontend specs explicitly allowed FastAPI to serve the build.
- API tests covered registered handlers but did not assert the response status
  and content type for frontend-looking or unknown backend paths.

## 3. Prevention Mechanisms

| Priority | Mechanism | Specific Action | Status |
| --- | --- | --- | --- |
| P0 | Architecture | Keep FastAPI API-only; do not register static mounts or SPA catch-all routes. | Done |
| P0 | Test coverage | Assert `/`, `/documents`, `/assets/*`, and unknown paths return JSON 404. | Done |
| P0 | Compatibility | Assert `GET /api/documents` still reaches the document handler. | Done |
| P1 | Documentation | Document separate ports and ownership in README and Trellis specs. | Done |

## 4. Systematic Expansion

- Misspelled non-`/api` URLs previously returned HTTP 200 HTML, hiding client
  integration mistakes; the API-only boundary removes this entire failure mode.
- Frontend production hosting remains a deployment responsibility outside the
  FastAPI application.

## 5. Knowledge Capture

- [x] Updated `.trellis/spec/backend/api-guidelines.md`.
- [x] Updated `.trellis/spec/frontend/directory-structure.md`.
- [x] Added backend route-boundary regression coverage.
- [x] Confirmed there is no `src/templates/markdown/spec` tree to synchronize.
