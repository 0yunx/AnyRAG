# RAG invocation tracing

## Goal

Define and implement a file-backed invocation-log convention so operators can
inspect a component's documentation and per-call JSON records to identify where
an RAG or LangChain invocation failed.

## Confirmed Facts

- FastAPI creates or validates `X-Request-ID` for every HTTP request and
  exposes it in responses.
- The application currently logs only selected HTTP failures through Python's
  standard logging API; it has no per-invocation event model or configured
  trace sink.
- Direct `/rag/ask` and `/agent/chat` converge on the typed RAG answer
  workflow. The Agent path calls that workflow through its one RAG tool.
- Reranking has distinct typed network and Cohere-service errors that should
  become traceable without recording secrets, questions, prompts, raw chunks,
  or provider bodies.
- The versioned logging specification lives in `docs/log/`; its first
  component document is `docs/log/langchain.md`.  Runtime JSON belongs outside
  the source tree.
- Each model invocation must emit one JSON document that records the call
  process, token usage when available, success or failure, and metadata broadly
  comparable to LangSmith.  The log must be sufficient to locate the failing
  component without exposing sensitive content.
- A non-streaming LangChain `model.invoke()` result is an `AIMessage` with
  message identity/type/name, `content`, `additional_kwargs`,
  `response_metadata`, parsed and invalid tool calls, and normalized
  `usage_metadata`; a token-only summary is insufficient for the requested
  call record.
- In the installed `langchain-openai` 1.3.5 / `langchain-core` 1.4.9,
  `model.stream()` yields `AIMessageChunk` objects.  Text deltas and tool-call
  argument deltas are independent chunks; `finish_reason` and optional token
  usage may arrive in separate final chunks.  The final message is formed by
  aggregating all chunks.
- Stream chunks are transient implementation details: the record keeps one
  running aggregate and serializes it as an invoke-shaped `AIMessage`.  It does
  not retain the chunk sequence.
- Local invocation records retain complete model output content, raw and parsed
  tool-call arguments, `additional_kwargs`, response metadata, invalid tool
  calls, and normalized usage.  These are sensitive local records and are never
  committed or copied to ordinary application logs.
- LangChain logging is mandatory because the Agent may make more than one model
  call around its RAG tool.  LlamaIndex logging is also required: direct
  `/rag/ask` bypasses LangChain, and Agent requests need a separate record for
  retrieval/reranking/synthesis failures inside the typed RAG workflow.

## Requirements

- Add safe, correlated file-backed records for each RAG invocation and its
  outcome.
- Document every logged component in `docs/log/`, beginning with LangChain;
  the documentation explains its scope, record schema, error locations, and
  safe inspection procedure.
- Record a single JSON document for each model invocation, with a stable
  invocation identifier, request correlation identifier, component/provider and
  model metadata, timing, token usage when supplied by the provider, final
  outcome, and a safe error code/type on failure.
- Preserve the complete LangChain result shape required for diagnosis,
  including response metadata, normalized usage, tool calls, invalid tool
  calls, and the final aggregation when streaming is used.
- For streaming, retain only the running aggregate, completion flag, and chunk
  count.  The final `content` and tool parameters use the same schema as
  `model.invoke()`; individual chunks are not persisted.
- Instrument LlamaIndex at the project-owned `LlamaIndexAnswerWorkflow`
  boundary.  Record stable workflow stages and typed errors without enabling a
  global LlamaIndex callback manager or duplicating LangChain records.
- Preserve the existing secret-safe logging rules and typed API behavior.
- Write runtime JSON records to a configured runtime directory rather than the
  source tree; the initial location will be `data/logs/langchain/`.

## Out of Scope

- Sending traces to LangSmith or any remote observability service.
- Recording questions, prompts, retrieved chunks, API keys, credential-bearing
  URLs, or raw provider request bodies.
- Changing API response contracts or Agent/RAG ownership boundaries.

## Acceptance Criteria

- [x] A documented layout identifies the first component document as
  `docs/log/langchain.md` and explains how an operator finds a failed
  invocation.
- [x] A successful and a failed model invocation each create one schema-valid,
  secret-safe JSON record with correlation, timing, outcome, and token fields.
- [x] Token values are explicitly nullable/unavailable when the provider does
  not report usage; logs never fabricate usage values.
- [x] Both direct RAG and Agent-mediated RAG records can be correlated to their
  HTTP request without duplicating or losing the invocation relationship.
- [x] LangChain model calls and LlamaIndex RAG workflow calls have separate
  component records under the same HTTP `trace_id`.
- [x] Streaming and non-streaming results serialize to the same complete
  `AIMessage` field set; streaming does not persist per-chunk data.
- [x] Tests cover success, failure with a partial stream, unavailable token
  usage, credential redaction, tool-call aggregation, and write failure
  behavior.

## Notes

- Keep `prd.md` focused on requirements, constraints, and acceptance criteria.
- Lightweight tasks can remain PRD-only.
- For complex tasks, add `design.md` for technical design and `implement.md` for execution planning before `task.py start`.
