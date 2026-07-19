# LLM Processing Reliability

## Goal

Apply bounded classified retry and content-addressed caching to extraction, summaries, and
keyword processing.

## Requirements

- Reuse existing OpenAI-compatible clients and schemas.
- Retry only transient timeout, connection, rate-limit, and 5xx failures.
- Fail immediately for auth, configuration, and permanent content errors.
- Cache only validated results using content/model/prompt/schema keys.
- Preserve bounded extraction concurrency, deterministic ordering, and one schema repair.

## Acceptance Criteria

- Valid cache hits avoid provider calls and invalid entries are replaced.
- Retry and repair budgets are bounded and tested for all three paths.
- Keyword failure degrades to direct retrieval with structured diagnostics.
