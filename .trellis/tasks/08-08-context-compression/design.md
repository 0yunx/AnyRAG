# Design: Cache-Aware Progressive Context Compression

## 0. Governing constraint: provider KV cache

Prefix caches match token prefixes: the first differing token at position i
invalidates everything after i. Mutable blocks placed before the transcript
(memory/evidence/archive sections that change every turn) force a full
re-prefill of the tail each turn. Compression that deletes mid-transcript
messages is likewise a full cache reset. Therefore layout and compression are
designed so that:

1. Mutations happen at the tail (append-only) or rarely (snapshot bump).
2. Physical rewrites happen only at epoch rollovers, amortized over >=15 turns.

Context layout (breakpoint = provider cache breakpoint):

    [STATIC PREFIX]  system + tool schemas + policies          -- breakpoint 1
    [STATE SNAPSHOT v{n}] goal + pinned memory + timeline ptr  -- breakpoint 2
    [APPEND-ONLY TRANSCRIPT] user/assistant/tool messages      -- rolling bp 3
        retrieval results are tail-appended tool messages
    [CURRENT INPUT]

Forbidden in prefix: timestamps, request ids, unstable key ordering.

## 1. Layer 1 — Archive Summary (git log, storage + retrieval layer)

ArchiveEntry fields: archive_id, session_id, seq, turn_range, prev_hash,
content_hash, created_at, goal_delta, completed[], decisions[], facts[],
open_questions[], references[{document_id, chunk_id, source_path, quote}],
token_count, superseded_by_rollup.

- Append-only, one entry per turn with substantive delta; trivial turns merge
  into a pending buffer. Generated asynchronously after the answer.
- Entries are NOT injected into context. On-demand access via
  search_archive / read_entry tools; snapshot carries only a one-line pointer.
- Anti-bloat: entry <= 350 tokens (validate, one stricter rewrite, then trim
  facts); stable facts promoted to semantic memory and referenced by id;
  ArchiveRollup (append-only checkpoint) after 20 un-rolled entries or when
  the archive injection budget (12k) overflows — old ranges then inject the
  rollup instead of raw entries.

## 2. Layer 2 — Auto Compact

Trigger points: before context assembly each turn, and after retrieval
injection (the burst growth source). At most one compact per turn.

- L2a cache-preserving trims (usage >= 85%): never touch the transcript.
  Cut future injections only — reduce retrieval budget, slim snapshot, stop
  injecting non-essentials, dedupe newly retrieved chunks by chunk_id.
- L2b epoch rollover (L2a insufficient or usage >= 95%): physical rewrite to
  [static prefix][new snapshot][compression checkpoint][last K=6 turns].
  Eviction priority: duplicate chunks > stale scratchpad > archive-covered
  raw messages > low-relevance uncited chunks > old entries under rollup >
  low-score memory. Never evict: current goal, pinned memory, last K turns,
  sources cited by the pending answer, tool_call/result pairing integrity.
- Post-compact verify: must drop below 70% (or gain >= 15%), else record a
  NO_GAIN failure and escalate.

## 3. Layer 3 — LLM Full Compression (port only in this task)

Phase 1 memory compression: extract stable facts (confidence + validity),
delete ephemeral state, newer-wins with provenance; target MemoryPack <= 8k,
must reduce >= 30%. Phase 2 full compression: rebuild CompactContext
(narrative summary + fact table + decision log + open questions + per-document
retrieval digest with citation ids + last 2-3 turns verbatim), replace
messages, must reduce >= 50%. temperature=0, schema validation, optional
entailment spot-check. Failure of validation -> breaker.

## 4. Token budget (128k window)

Reserve: output 6k, system 2k, safety 4k. Working budget ~116k:
goal+pinned 4k / last-6-turns 24k / evidence <=40k elastic / archive 12k /
memory pack 8k / scratchpad 4k / headroom ~24k.

Watermarks: 70% advisory (cut retrieval budget 30%, stop archive injection),
85% L2a, 95% hard gate (must be <85% before the LLM call; else L2b/L3 or
degraded). Incremental ledger: per-item token count cached by content hash;
per-bucket totals in session state (Redis in production).

## 5. Circuit breaker

Failure reasons: NO_GAIN, RE_OVERFLOW, INVALID_OUTPUT, LLM_ERROR, TIMEOUT.
Retry only LLM_ERROR/TIMEOUT (exp backoff, max 2). 3 consecutive failures ->
OPEN: stop auto L2/L3 (L1 archiving continues), run deterministic degraded
truncation (evict uncited chunks -> slim snapshot+rollup only -> hard clip to
goal + pinned + last 2 turns + top-3 chunks -> else respond with safe-state
notice). Cooldown 30min -> HALF_OPEN: one trial L2; success resets, failure
re-opens with doubled cooldown (cap 4h). Separate global breaker for the
compression LLM endpoint.

## 6. LangGraph integration

State: messages (add_messages), goal, retrieval segment, memory_pack,
token_ledger, compression meta, breaker. Nodes: budget_check -> route
(ok/l2a/l2b/l3/degraded) -> retrieve -> budget_check -> assemble -> agent ->
{archive_writer (async fan-out), END}. Compaction nodes idempotent via
content-hash keys; per-session lock; checkpointer persists ledger+breaker.

## 7. Monitoring targets

kv_cache_hit_rate, cached vs uncached prompt tokens,
prefix_invalidation_events_total{reason}, epoch_length_turns (target >=15),
token usage ratio per bucket, compression_{triggered,gain,duration,failures},
breaker state/opens, degraded totals, faithfulness spot-check failures.
