# Backend Logging Guidelines

Use Python logging until a project-wide structured logger is adopted. Configure handlers once at application startup; modules use named loggers and never configure handlers.

Every API-triggered ingestion/query event carries a request or correlation ID. Prefer stable fields such as event, document_id, collection, provider, chunk_count, and duration_ms.

- DEBUG: local diagnostics, normally disabled.
- INFO: lifecycle events and successful summaries.
- WARNING: recoverable degradation/retry.
- ERROR: failed operation, with exception information at the handling boundary.

Log document IDs, provider names, counts, durations, safe codes, and source paths relative to fixed `data/documents/` in the MVP. Never put .env values, access tokens, credential-bearing URLs, raw documents/prompts, or whole provider payloads in ordinary Python logs. Token usage counts are not credentials and may appear in invocation records. Avoid print() in application modules; the current main.py print is only a scaffold.

## Scenario: Local invocation records

### 1. Scope / Trigger

Use this contract for LangChain model calls and the project-owned LlamaIndex
RAG workflow.  Invocation records are local sensitive JSON data used for
diagnosis.  They are separate from ordinary Python operational logs.

### 2. Signatures

```python
@dataclass(frozen=True)
class InvocationContext:
    trace_id: str
    route: str | None

class InvocationLogSink(Protocol):
    def write(self, record: Mapping[str, object]) -> None: ...

async def answer(
    *, question: str, options: QueryOptions, context: InvocationContext
) -> RagAnswer: ...
```

`api/` creates the context from the validated `X-Request-ID`.  Agent and RAG
workflow ports receive it explicitly; do not introduce request-global state.

### 3. Contracts

- `INVOCATION_LOG_DIRECTORY` is optional and defaults to `data/logs`.
- Files use `data/logs/{component}/YYYY-MM-DD/{invocation_id}.json` and one
  invocation ID always maps to one atomically replaced file.
- The common envelope owns schema version, event, invocation/trace/parent IDs,
  component, operation, stage, provider/model, route, UTC timestamps, duration,
  outcome, stream summary, normalized token counts, and safe error.
- LangChain records retain complete serialized `AIMessage` output, raw and
  parsed tool arguments, response metadata, invalid tool calls, and usage.
- Streaming keeps one aggregate plus chunk count; never persist a chunk list.
- LlamaIndex records for the local console retain the question, final answer,
  safe source IDs/relative paths/scores/excerpts, and measured stages. These
  remain ignored local sensitive data and are never ordinary operational logs.
- Model content and tool arguments may exist only in the ignored invocation
  directory.  Never copy them into ordinary logs, API errors, commits, or
  remote telemetry.

### 4. Validation & Error Matrix

| Condition | Required behavior |
| --- | --- |
| invalid internal component/invocation path segment | reject the write and emit safe `invocation_log_write_failed` |
| JSON serialization, directory, or replace failure | do not change the business result/exception; emit safe failure type only |
| provider supplies no usage | `tokens.availability=unavailable`; all counts `null` |
| streaming fails after output | retain aggregate, set `stream.completed=false`, preserve original exception |
| Cohere transport/service error in RAG | LlamaIndex stage `rerank` with the matching typed safe code |

### 5. Good / Base / Bad Cases

- Good: one `/agent/chat` request produces one or more LangChain model records
  plus one LlamaIndex RAG record with the same `trace_id`.
- Base: a direct `/rag/ask` no-match writes one successful LlamaIndex record
  with zero safe sources and unavailable usage.
- Bad: logging every stream chunk, logging input messages, estimating token
  counts, enabling a global SDK callback, or failing the API because disk
  logging failed.

### 6. Tests Required

- JSON sink: started-to-final replacement, UTF-8 content, safe path layout,
  non-fatal write failure.
- LangChain: invoke message field fidelity, tool arguments, usage mapping,
  successful stream aggregation, partial stream failure, no chunk array.
- LlamaIndex: answered/no-match result, safe sources, typed rerank failures,
  no question or retrieved text.
- API/Agent: request ID reaches both orchestration owners without changing HTTP
  DTOs or making a network request.
- Trace reader: corrupt/unknown JSON is isolated; the public projection renames
  safe errors and omits raw exception types, provider bodies, paths, and keys.

### 7. Wrong vs Correct

```python
# Wrong: hidden request state and unbounded per-token persistence.
for chunk in model.stream(messages):
    write_json({"question": question, "chunk": chunk.model_dump()})

# Correct: explicit correlation and one final aggregate.
callback = LangChainInvocationCallback(
    invocation_logger=logger,
    context=InvocationContext(request_id, "/agent/chat"),
    provider="openai_compatible",
    model=model_name,
)
await agent.ainvoke(input_value, config={"callbacks": [callback]})
```
