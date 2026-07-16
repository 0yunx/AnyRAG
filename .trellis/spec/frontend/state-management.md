# Frontend State Management

No frontend state library is selected. The established boundary is that retrieval, ingestion status, and document metadata are server-owned data exposed by FastAPI. A future client must not reimplement RAG, vector-store, or database state in the browser.

The first frontend task must choose how to separate local UI state, URL state, and cached server state, and model failed/in-progress ingestion from the backend API rather than guessing from client-only state.
