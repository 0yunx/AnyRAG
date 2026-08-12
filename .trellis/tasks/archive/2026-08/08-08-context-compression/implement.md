# Implementation Notes

## File map (all new)

- `src/backend/agents/context/models.py` — frozen data model: ArchiveEntry /
  ArchiveRollup (hash-chained), MemoryItem, StateSnapshot, TranscriptBlock
  (atomic turn unit), EvidenceItem, CompactMarker, BreakerState, literal aliases
- `src/backend/agents/context/ledger.py` — TokenLedger (incremental, per-bucket,
  sha256 content keys) + 70/85/95 watermark classification + conservative
  fallback tokenizer (chars/4 x 1.15)
- `src/backend/agents/context/archive.py` — build/verify git-log chain, rollup
  triggers (20 live entries or budget overflow), contiguous-range rollups
- `src/backend/agents/context/compact.py` — plan_l2a_trims (evidence-only,
  transcript untouched), plan_epoch_rollover (priority eviction with protected
  set), plan_degraded_truncation (3-step, always respondable), sufficient_gain,
  memory_importance
- `src/backend/agents/context/breaker.py` — CircuitBreaker: 3 consecutive
  failures -> OPEN, cooldown -> HALF_OPEN trial, doubled cooldown on repeated
  failure (cap 4h), retry only for llm_error/timeout (max 2)
- `src/backend/agents/context/assembly.py` — fixed segment order with cache
  breakpoints; snapshot version bumps only on material change
- `src/backend/agents/context/controller.py` — loop-free routing:
  l2a -> epoch_rollover -> l3 -> degraded, breaker OPEN forces degraded
- `src/backend/agents/context/graph.py` — LangGraph StateGraph adapter; ports:
  TurnRetriever / AgentInvoker / ContextCompressor / ArchiveStore /
  ArchiveSummarizer; retrieval enters as tail-appended tool_call+tool message
  pair; compaction nodes are idempotent and self-record into failed_routes
- `tests/backend/agents/context/` — 44 tests, network-free
  (test_context_graph.py named to avoid basename collision with
  tests/backend/core/test_graph.py)

## Verification (2026-08-08)

- pytest tests/backend/agents/context: 44 passed
- pytest tests (full): 590 passed, 1 pre-existing unrelated failure
  (tests/backend/api/test_app.py OpenAPI upload content types, from commit
  54e5f7c multimodal ingestion)
- ruff check src tests: clean for new files (2 pre-existing E402 in
  src/backend/main.py)
- mypy src/backend/agents/context: no issues (9 files)

## Follow-ups (not in scope)

- Postgres tables (session_archive_entry, memory_item) + alembic migration;
  ArchiveStore adapter over `backend/persistence`
- LLM-backed ContextCompressor + ArchiveSummarizer behind existing provider
  config; entailment spot-check hook
- Swap AgentChatWorkflow onto build_context_graph with checkpointer and
  session-id plumbing through the API layer
- Real provider tokenizer injection (tiktoken) + metrics export
  (kv_cache_hit_rate, epoch_length_turns, compression_*)
