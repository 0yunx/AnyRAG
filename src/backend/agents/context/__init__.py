"""Cache-aware context compression core for the AnyRAG agent.

Public surface: ledger (token budgets), archive (git-log summaries), compact
(deterministic planners), breaker (failure circuit), assembly (KV-cache-aware
layout), controller (routing), graph (LangGraph adapter).
"""

from backend.agents.context.archive import (
    ENTRY_TOKEN_LIMIT,
    ROLLUP_ENTRY_THRESHOLD,
    build_entry,
    build_rollup,
    needs_rollup,
    verify_chain,
)
from backend.agents.context.assembly import (
    AssembledContext,
    Segment,
    assert_cache_safe_order,
    assemble,
    build_snapshot,
)
from backend.agents.context.breaker import BreakerConfig, CircuitBreaker, initial_state
from backend.agents.context.compact import (
    CompactConfig,
    plan_degraded_truncation,
    plan_epoch_rollover,
    plan_l2a_trims,
    sufficient_gain,
)
from backend.agents.context.controller import RouteDecision, route_after_budget
from backend.agents.context.ledger import (
    DEFAULT_BUDGET_TOKENS,
    TokenLedger,
    UsageReport,
    classify_usage,
    count_tokens,
)
from backend.agents.context.models import (
    ArchiveEntry,
    ArchiveRollup,
    BreakerState,
    ChunkRef,
    CompactMarker,
    EvidenceItem,
    MemoryItem,
    StateSnapshot,
    TranscriptBlock,
)

__all__ = [
    "ENTRY_TOKEN_LIMIT",
    "ROLLUP_ENTRY_THRESHOLD",
    "ArchiveEntry",
    "ArchiveRollup",
    "AssembledContext",
    "BreakerConfig",
    "BreakerState",
    "ChunkRef",
    "CircuitBreaker",
    "CompactConfig",
    "CompactMarker",
    "DEFAULT_BUDGET_TOKENS",
    "EvidenceItem",
    "MemoryItem",
    "RouteDecision",
    "Segment",
    "StateSnapshot",
    "TokenLedger",
    "TranscriptBlock",
    "UsageReport",
    "assert_cache_safe_order",
    "assemble",
    "build_entry",
    "build_rollup",
    "build_snapshot",
    "classify_usage",
    "count_tokens",
    "initial_state",
    "needs_rollup",
    "plan_degraded_truncation",
    "plan_epoch_rollover",
    "plan_l2a_trims",
    "route_after_budget",
    "sufficient_gain",
    "verify_chain",
]
