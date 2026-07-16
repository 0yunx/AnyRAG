# Backend Quality Guidelines

## Required practices

- Keep FastAPI, LlamaIndex, LangChain, ChromaDB, and provider SDKs behind their owning module boundary.
- Read secrets/endpoints from .env; add a checked-in .env.example only with the first configuration module.
- Use explicit types at public/API boundaries and Pydantic validation for requests.
- Add or update pytest coverage for every behavior change. Mock networked/paid provider APIs.
- Test the Markdown-only MVP rule and the standard API error response.

## Review checklist

- Is a source transformed through loader → parser → preprocess → chunker → embedding → vector store without bypassing validation?
- Does API code avoid provider, ChromaDB, and database client details?
- Can a retrieved vector be traced to its source document?
- Are failures safe and consistently shaped?
- Are secrets and raw document content absent from logs/tests?
- Are dependencies necessary for this MVP?

## Forbidden

Direct ChromaDB calls from routers/agents, scattered provider conditionals, silent fallback from failed embedding to empty results, arbitrary client-supplied local paths, and default tests that call external APIs.

No lint/type/test commands exist yet. The first backend feature must add them to pyproject.toml and run them; do not claim passing checks that do not exist.
