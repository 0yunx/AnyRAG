# Frontend Directory Structure

src/frontend is reserved for a future independent client application. It does not exist in the MVP and must remain separate from src/backend; Python backend modules must not contain browser assets or client state.

    src/
    ├── backend/   Python FastAPI/RAG application
    └── frontend/  Future standalone client

Do not pre-create speculative route/component folders. The first frontend task chooses the framework layout and replaces this page with actual paths for routes, features, shared UI, assets, and API client code.
