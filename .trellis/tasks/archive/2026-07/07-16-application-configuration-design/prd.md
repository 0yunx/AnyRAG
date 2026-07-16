# Define Application Configuration Contract

## Goal

Publish the single `.env` contract for runtime URLs, API keys, models, and
database/vector persistence locations; keep loading/validation inside one
application-composition boundary.

## Confirmed Facts

- LLM and embedding endpoints use the OpenAI-compatible protocol. SiliconFlow
  is configured by values, not a vendor-specific module.
- The MVP embedding model is `BAAI/bge-m3`; SQLite and local persistent Chroma
  locations are runtime configuration, not source constants.
- The fixed Markdown source directory remains `data/documents/`, not `.env`.
- Tests never load a real `.env` or contact external services. Pytest design is
  explicitly deferred until the implementation is complete.

## Requirements

- Define required `.env` keys, validation, redaction, example file, ownership,
  and the immutable settings interface.
- Update existing design documents to use configured Chroma persistence.

## Acceptance Criteria

- [x] A configuration design and safe `.env.example` are present.
- [x] Model/API/database/vector locations and secrets have explicit semantics.
- [x] No workflow/router reads environment variables directly.

## Open Questions

No blocking open questions remain.
