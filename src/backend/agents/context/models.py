"""Frozen data model for cache-aware context compression.

Storage-agnostic values shared by the ledger, archive chain, compaction
planners, circuit breaker, and LangGraph adapter. Nothing here performs I/O.
"""

import dataclasses
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

# ---------------------------------------------------------------------------
# Literal aliases
# ---------------------------------------------------------------------------

Bucket = Literal[
    "static_prefix",
    "goal",
    "snapshot",
    "pinned_memory",
    "memory",
    "archive",
    "evidence",
    "transcript",
    "scratchpad",
]

Watermark = Literal["ok", "advisory", "auto_compact", "hard_gate"]

CompactionRoute = Literal["ok", "advisory", "l2a", "epoch_rollover", "l3", "degraded"]

CompressionLayer = Literal["l2a", "l2b", "l3_mem", "l3_full", "degraded"]

FailureReason = Literal["no_gain", "re_overflow", "invalid_output", "llm_error", "timeout"]

BreakerStatus = Literal["closed", "open", "half_open"]

MemoryKind = Literal["profile", "preference", "fact", "decision", "constraint"]

MemoryScope = Literal["user", "session"]


# ---------------------------------------------------------------------------
# Layer 1: archive chain (git log style)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ChunkRef:
    """Provenance pointer from an archive entry back to an indexed chunk."""

    document_id: str
    chunk_id: str
    source_path: str
    quote: str


@dataclass(frozen=True)
class ArchiveEntry:
    """One immutable, hash-chained per-turn summary. Never updated in place."""

    archive_id: str
    session_id: str
    seq: int
    turn_start: int
    turn_end: int
    prev_hash: str
    content_hash: str
    created_at: datetime
    goal_delta: str | None
    completed: tuple[str, ...]
    decisions: tuple[str, ...]
    facts: tuple[str, ...]
    open_questions: tuple[str, ...]
    references: tuple[ChunkRef, ...]
    token_count: int
    superseded_by_rollup: str | None = None

    def with_rollup(self, rollup_id: str) -> "ArchiveEntry":
        """Return a copy marked as covered by a rollup (the only allowed derivation)."""
        return dataclasses.replace(self, superseded_by_rollup=rollup_id)


@dataclass(frozen=True)
class ArchiveRollup:
    """Append-only checkpoint condensing a contiguous entry range."""

    rollup_id: str
    session_id: str
    first_seq: int
    last_seq: int
    prev_hash: str
    content_hash: str
    created_at: datetime
    goal_summary: str
    completed: tuple[str, ...]
    decisions: tuple[str, ...]
    facts: tuple[str, ...]
    open_questions: tuple[str, ...]
    references: tuple[ChunkRef, ...]
    token_count: int


# ---------------------------------------------------------------------------
# Semantic memory
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MemoryItem:
    """Stable cross-turn knowledge. Pinned items are never evicted."""

    memory_id: str
    scope: MemoryScope
    kind: MemoryKind
    content: str
    confidence: float
    source_refs: tuple[str, ...]
    pinned: bool
    created_at: datetime
    updated_at: datetime
    expires_at: datetime | None
    access_count: int
    last_accessed_at: datetime
    token_count: int = 0


# ---------------------------------------------------------------------------
# Context assembly (cache-aware layout)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StateSnapshot:
    """Versioned low-frequency state block placed between prefix and transcript."""

    version: int
    goal: str
    pinned_render: tuple[str, ...]
    timeline_pointer: str
    text: str
    content_hash: str
    token_count: int


# ---------------------------------------------------------------------------
# Compaction planning
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TranscriptBlock:
    """One atomic transcript unit: a full turn (user + tool results + assistant).

    Atomicity at block level keeps tool_call/tool_result pairing intact:
    planners only ever add or remove whole blocks.
    """

    block_id: str
    turn_index: int
    token_count: int
    message_ids: tuple[str, ...]
    covered_by_archive: bool
    cited: bool
    kind: Literal["turn", "note"] = "turn"


@dataclass(frozen=True)
class EvidenceItem:
    """One retrieval result riding the append-only stream."""

    evidence_id: str
    chunk_id: str
    document_id: str
    token_count: int
    score: float
    cited: bool
    injected_turn: int


@dataclass(frozen=True)
class CompactMarker:
    """Audit trail written into state after every compaction."""

    marker_id: str
    layer: CompressionLayer
    freed_tokens: int
    removed_item_ids: tuple[str, ...]
    created_at: datetime


# ---------------------------------------------------------------------------
# Circuit breaker
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FailureRecord:
    reason: FailureReason
    detail: str
    turn: int
    at: datetime


@dataclass(frozen=True)
class BreakerState:
    status: BreakerStatus
    consecutive_failures: int
    opened_at: datetime | None
    cooldown_sec: float
    last_failure: FailureRecord | None
