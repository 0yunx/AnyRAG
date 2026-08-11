# Agent Context Compression Guidelines

## 1. Scope / Trigger

Use this contract when changing multi-turn agent context handling: message
history, retrieval-result injection, memory, summarization/compaction, or the
`backend/agents/context/` package. The governing constraint is the provider
KV prefix cache: the first differing token invalidates everything after it.

## 2. Signatures

```python
# src/backend/agents/context/ledger.py
class TokenLedger: ...           # incremental per-bucket accounting + watermarks
def count_tokens(text: str) -> int: ...  # conservative fallback estimator

# src/backend/agents/context/archive.py
def build_entry(..., prev: ArchiveEntry | None) -> ArchiveEntry: ...
def verify_chain(entries: Sequence[ArchiveEntry]) -> bool: ...
def needs_rollup(entries: Sequence[ArchiveEntry], *, budget_tokens: int) -> bool: ...

# src/backend/agents/context/compact.py
def plan_l2a_trims(*, evidence: Sequence[EvidenceItem], config: CompactConfig) -> TrimPlan: ...
def plan_epoch_rollover(*, blocks, evidence, memories, current_total, config, now) -> RolloverPlan: ...
def plan_degraded_truncation(*, blocks, evidence, current_total, config) -> DegradedPlan: ...

# src/backend/agents/context/breaker.py
class CircuitBreaker: ...        # CLOSED / OPEN / HALF_OPEN with cooldown backoff

# src/backend/agents/context/controller.py
def route_after_budget(*, usage: UsageReport, breaker: BreakerState, compaction_allowed: bool, attempted_routes: tuple = ()) -> RouteDecision: ...

# src/backend/agents/context/graph.py
def build_context_graph(... ) -> CompiledStateGraph: ...
```

## 3. Contracts

- Context layout is fixed: `[static prefix][state snapshot v{n}][append-only
  transcript][current input]`. Never insert mutable content before the
  transcript; retrieval results enter as tail-appended tool messages.
- Static prefix and snapshot contain no timestamps, request ids, or unstable
  serialization. Snapshot bumps only on material change (goal change, pinned
  memory write, rollup produced), debounced to turn end.
- Transcript history is append-only between epoch rollovers. `tool_call` and
  its tool result are kept/removed atomically. Retrieval payloads are counted
  once: per item in the evidence bucket, never inside transcript block totals.
- Archive entries are append-only with `prev_hash` chaining; entry bodies are
  <= 350 tokens (`build_entry` raises beyond `ENTRY_TOKEN_LIMIT`); they are
  retrieved on demand, never bulk-injected.
- L2a trims never mutate the transcript. L2b/L3 physical rewrites happen only
  at epoch rollover and must re-verify token gain (>= 15% or below 70%).
- Never evict: current goal, pinned memory, last K=6 turns, sources cited by
  the pending answer.
- Every compression path ends in a respondable context; failures feed the
  circuit breaker (3 consecutive -> OPEN -> degraded truncation only).
- Compaction nodes are idempotent under LangGraph retries (content-hash keys)
  and never call networked providers from default tests.

## 4. Validation & Error Matrix

| Condition | Required result |
| --- | --- |
| snapshot content unchanged | snapshot version unchanged; cache breakpoint intact |
| retrieval injection burst past 85% | L2a trims planned without transcript mutation |
| usage >= 95% after L2a | epoch rollover or L3 route; hard gate before LLM call |
| compaction output >= input (NO_GAIN) | failure recorded; escalate; never swap in the larger output |
| 3 consecutive compression failures | breaker OPEN; auto-compaction off; degraded truncation |
| tool_call without paired result in plan | planner rejects or repairs atomically; never emits dangling calls |

## 5. Good / Base / Bad Cases

- Good: a 60k-token transcript turn prefills only the new ~3k tokens; epoch
  rollover pays one re-prefill then resumes append-only for >= 15 turns.
- Base: snapshot bump invalidates the transcript cache once, debounced to at
  most one bump per turn.
- Bad: injecting a per-turn refreshed EVIDENCE/MEMORY block before the
  transcript, or deleting single mid-transcript messages to save tokens.

## 6. Tests Required

- Ledger: incremental counting, bucket totals, watermark classification.
- Archive: chain build/verify, seq monotonicity, rollup trigger conditions.
- Compact: eviction priority order, protected items survive, pairing atomicity.
- Breaker: full CLOSED -> OPEN -> HALF_OPEN -> CLOSED/OPEN cycle with cooldown.
- Controller: deterministic routing for every usage x breaker combination.
- Graph: a compiled graph turn with fakes, network-free.

## 7. Wrong vs Correct

```python
# Wrong: mutable evidence block before history kills the prefix cache.
prompt = [system, evidence_block(rerank_every_turn), *history, user]

# Correct: retrieval rides the append-only stream as a tool message.
transcript = [*transcript, user_msg, retrieval_tool_msg, assistant_msg]
```
