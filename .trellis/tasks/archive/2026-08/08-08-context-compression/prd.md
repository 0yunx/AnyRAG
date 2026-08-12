# Cache-Aware Context Compression Module

## Background

The AnyRAG agent is a multi-turn knowledge-QA RAG agent on LangGraph with a 128k
token context window. Long sessions accumulate dialogue history, retrieval
results, intermediate state, and long-term memory. We need progressive context
compression that preserves answer quality while bounding token cost.

Key constraint confirmed in review: the context assembly layout must be
KV-cache-aware. Mutable blocks injected before the dialogue history invalidate
the provider prefix cache on every change; physical removal of mid-transcript
messages is a cache-reset event. Therefore:

- Static Prefix (stable) — system prompt + tool schemas, never changes
- Append-only History — transcript only grows by appending; retrieval results
  enter the stream as tail-appended tool messages (tool-mediated retrieval)
- State Snapshot — goal/pinned memory/timeline pointer, versioned, bumped only
  on material change
- Compression = epoch rollover — physical rewrites happen only at epoch
  boundaries, paying one re-prefill then resuming append-only

## Scope (this task)

1. Deterministic core package `backend/agents/context/`:
   - `models.py` — ArchiveEntry (git-log chain), ArchiveRollup, MemoryItem,
     StateSnapshot, BreakerState, failure taxonomy, compact markers
   - `ledger.py` — incremental token ledger with per-bucket accounting and
     70/85/95% watermarks; pluggable tokenizer with conservative fallback
   - `archive.py` — archive chain construction/verification and rollup
     decisions (pure logic, storage behind a protocol)
   - `compact.py` — L2a cache-preserving trim planner + L2b epoch rollover
     planner with priority eviction and protected-item rules
   - `breaker.py` — failure counter + CLOSED/OPEN/HALF_OPEN circuit breaker
     with exponential cooldown
   - `assembly.py` — cache-aware layout builder and snapshot versioning
   - `controller.py` — compression routing (ok / l2a / l2b / l3 / degraded)
     from ledger + breaker state
2. LangGraph adapter `graph.py` — StateGraph wiring the pure core into nodes
   (budget_check / retrieve / agent / compact / degraded / archive_writer)
   with ports for LLM compression and stores; existing stateless
   `rag_agent.py` remains untouched.
3. Spec `.trellis/spec/backend/agent-context-guidelines.md` capturing the
   design as executable contracts.
4. Network-free pytest coverage for every deterministic behavior.

## Non-goals (follow-up tasks)

- Postgres tables + alembic migration for session_archive_entry / memory_item
- LLM-backed L3 compressor implementation against a real provider
- Swapping `AgentChatWorkflow` onto the stateful graph (needs checkpointer +
  session-id plumbing through the API layer)
- Metrics export (Prometheus) — logging hooks only in this task

## Acceptance Criteria

- Token ledger counts incrementally by content hash; watermarks classify into
  ok / advisory / auto-compact / hard-gate.
- Archive entries form a verifiable hash chain (prev_hash, monotonic seq);
  rollup decision fires at 20 un-rolled entries or archive budget overflow.
- L2a plans never mutate the transcript; L2b rollover protects current goal,
  pinned memory, last K turns, and cited sources, and keeps tool_call/result
  pairs atomic.
- Breaker opens after 3 consecutive failures, blocks auto-compaction while
  OPEN, allows one trial after cooldown via HALF_OPEN, doubles cooldown on
  repeated failure.
- Controller routes deterministically from usage ratio + breaker state;
  degraded path always yields a respondable context.
- Compiled LangGraph routes a session turn end-to-end with fakes, no network.
- `ruff check`, `mypy`, `pytest` all pass.
