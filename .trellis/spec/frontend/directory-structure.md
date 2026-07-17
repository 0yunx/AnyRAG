# Frontend Directory Structure

The React application is an independent pnpm package at `src/frontend`; Python modules never contain browser state.

```text
src/frontend/src/
├── app/       router, providers, application shell
├── api/       fetch transport, Zod schemas, standard errors
├── features/  query, documents, and traces pages
├── components/ shared controls only when reused
├── styles/    Tailwind entry and design tokens
└── test/      shared test setup and declarations
```

Use feature-local components until a UI element has real cross-feature reuse. Build output is `src/frontend/dist`; FastAPI may serve it, but source ownership remains in the frontend package.
