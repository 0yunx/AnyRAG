# Frontend Directory Structure

The React application is an independent pnpm package at `src/frontend`; Python modules never contain browser state.

```text
src/frontend/src/
├── app/       router, providers, application shell
├── api/       fetch transport, Zod schemas, standard errors
├── features/  documents, retrieval, API docs, and administrator pages
├── components/ shared controls only when reused
├── styles/    Tailwind entry and design tokens
└── test/      shared test setup and declarations
```

Use feature-local components until a UI element has real cross-feature reuse. Vite serves the development frontend on port 5173 and proxies `/api`, `/docs`, and `/openapi.json` to FastAPI on port 8000. Build output is `src/frontend/dist`; deploy it through a frontend/static host when needed. FastAPI remains API-only and never serves this directory.
