# Backend Error Handling

## Boundary rule

Low-level RAG modules raise typed domain failures. FastAPI translates known failures to HTTP responses. Do not return HTTPException from loaders, parsers, embeddings, vector storage, or workflows.

## Categories

- Invalid request, unsupported type, or unsafe source path: 400/422.
- Missing document, collection, or job: 404.
- State conflict such as an active duplicate ingestion: 409.
- Unavailable provider, parser, ChromaDB, or SQLite: 503 when retry may work.
- Unexpected failure: log with correlation ID and return 500.

## Response contract

    {
      "error": {
        "code": "unsupported_document_type",
        "message": "Only Markdown documents are supported in the MVP."
      }
    }

The code is stable for clients. The message is safe to show. Responses must never reveal stack traces, paths, provider payloads, credentials, or document content.

Validate external input at the FastAPI boundary, preserve the cause through exception chaining where useful, and log the error once where it becomes HTTP. Never use broad exception swallowing: it hides partial ingestion and conflates failures with empty retrieval.
