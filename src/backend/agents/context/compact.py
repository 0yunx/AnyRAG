"""Deterministic compaction planners.

L2a trims never mutate the transcript — they only cut future injections.
Epoch rollover (L2b) is the only place transcript blocks are physically
removed, and it always keeps the protected set: current goal, pinned memory,
the most recent K turns, and anything cited by the pending answer.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Sequence

from backend.agents.context.models import EvidenceItem, MemoryItem, TranscriptBlock


@dataclass(frozen=True)
class CompactConfig:
    budget_tokens: int = 116_000
    recent_turns: int = 6
    target_ratio: float = 0.70
    min_gain_ratio: float = 0.15
    evidence_score_floor: float = 0.35
    degraded_recent_turns: int = 2
    degraded_top_evidence: int = 3


@dataclass(frozen=True)
class TrimPlan:
    """L2a outcome: evidence-only removals plus future-injection throttles."""

    removed_evidence_ids: tuple[str, ...]
    freed_tokens: int
    retrieval_budget_scale: float
    stop_archive_injection: bool


@dataclass(frozen=True)
class RolloverPlan:
    """Epoch rollover outcome: the transcript rewrite plus side removals."""

    removed_block_ids: tuple[str, ...]
    kept_block_ids: tuple[str, ...]
    removed_evidence_ids: tuple[str, ...]
    removed_memory_ids: tuple[str, ...]
    freed_tokens: int
    projected_total: int
    checkpoint_required: bool = True


@dataclass(frozen=True)
class DegradedPlan:
    """Last-resort deterministic truncation; always yields a respondable state."""

    removed_block_ids: tuple[str, ...]
    kept_block_ids: tuple[str, ...]
    removed_evidence_ids: tuple[str, ...]
    kept_evidence_ids: tuple[str, ...]
    projected_total: int
    safe_state_notice: bool
    step_reached: Literal[1, 2, 3]


def plan_l2a_trims(
    *,
    evidence: Sequence[EvidenceItem],
    config: CompactConfig,
) -> TrimPlan:
    """Dedupe chunks and drop low-score uncited evidence. Transcript untouched."""
    best_by_chunk: dict[str, EvidenceItem] = {}
    for item in evidence:
        current = best_by_chunk.get(item.chunk_id)
        if current is None or (item.score, item.injected_turn) > (
            current.score,
            current.injected_turn,
        ):
            best_by_chunk[item.chunk_id] = item
    keep_ids = {item.evidence_id for item in best_by_chunk.values()}

    removed: list[str] = []
    freed = 0
    for item in evidence:
        duplicate = item.evidence_id not in keep_ids
        low_value = not item.cited and item.score < config.evidence_score_floor
        if duplicate or low_value:
            removed.append(item.evidence_id)
            freed += item.token_count
    return TrimPlan(
        removed_evidence_ids=tuple(removed),
        freed_tokens=freed,
        retrieval_budget_scale=0.7,
        stop_archive_injection=True,
    )


def memory_importance(item: MemoryItem, now: datetime) -> float:
    """Higher keeps longer. Pinned is infinite; expired is always first out."""
    if item.pinned:
        return float("inf")
    if item.expires_at is not None and item.expires_at <= now:
        return float("-inf")
    days_idle = max(0.0, (now - item.last_accessed_at).total_seconds() / 86_400)
    recency = 1.0 / (1.0 + days_idle)
    frequency = min(1.0, item.access_count / 20)
    return 0.3 * recency + 0.25 * frequency + 0.35 * item.confidence


def sufficient_gain(*, before: int, after: int, config: CompactConfig) -> bool:
    """A compaction only counts if it reaches target or frees >= min_gain."""
    if after < 0 or before <= 0:
        return False
    if after <= config.target_ratio * config.budget_tokens:
        return True
    return (before - after) >= config.min_gain_ratio * before


def plan_epoch_rollover(
    *,
    blocks: Sequence[TranscriptBlock],
    evidence: Sequence[EvidenceItem],
    memories: Sequence[MemoryItem],
    current_total: int,
    config: CompactConfig,
    now: datetime,
) -> RolloverPlan:
    """Physically rewrite history. Evict by priority until under target ratio."""
    ordered = sorted(blocks, key=lambda block: block.turn_index)
    recent_boundary = (
        ordered[-config.recent_turns].turn_index if len(ordered) > config.recent_turns else None
    )

    def block_protected(block: TranscriptBlock) -> bool:
        if block.cited:
            return True
        return recent_boundary is None or block.turn_index >= recent_boundary

    target = config.target_ratio * config.budget_tokens
    freed = 0

    removed_evidence: list[str] = []
    best_by_chunk: dict[str, EvidenceItem] = {}
    for item in evidence:
        current = best_by_chunk.get(item.chunk_id)
        if current is None or (item.score, item.injected_turn) > (
            current.score,
            current.injected_turn,
        ):
            best_by_chunk[item.chunk_id] = item
    keep_evidence = {item.evidence_id for item in best_by_chunk.values()}

    def evict_evidence(item: EvidenceItem) -> None:
        nonlocal freed
        removed_evidence.append(item.evidence_id)
        keep_evidence.discard(item.evidence_id)
        freed += item.token_count

    # Priority 1: duplicate + low-score uncited evidence.
    for item in evidence:
        if current_total - freed <= target:
            break
        duplicate = item.evidence_id not in keep_evidence
        low_value = not item.cited and item.score < config.evidence_score_floor
        if item.evidence_id in removed_evidence:
            continue
        if duplicate or low_value:
            evict_evidence(item)

    # Priority 2: archive-covered old blocks. Priority 3: uncovered uncited old blocks.
    removed_blocks: list[str] = []
    for covered_first in (True, False):
        for block in ordered:
            if current_total - freed <= target:
                break
            if block_protected(block) or block.block_id in removed_blocks:
                continue
            if block.covered_by_archive != covered_first:
                continue
            removed_blocks.append(block.block_id)
            freed += block.token_count

    # Priority 4: remaining uncited evidence, lowest score first.
    for item in sorted(evidence, key=lambda it: (it.score, it.injected_turn)):
        if current_total - freed <= target:
            break
        if item.cited or item.evidence_id in removed_evidence:
            continue
        evict_evidence(item)

    # Priority 5: non-pinned memory, least important first (expired always out).
    removed_memory: list[str] = []
    ranked = sorted(memories, key=lambda memory: memory_importance(memory, now))
    for memory in ranked:
        if current_total - freed <= target:
            break
        if memory.pinned:
            continue
        removed_memory.append(memory.memory_id)
        freed += memory.token_count

    kept = [block.block_id for block in ordered if block.block_id not in removed_blocks]
    return RolloverPlan(
        removed_block_ids=tuple(removed_blocks),
        kept_block_ids=tuple(kept),
        removed_evidence_ids=tuple(removed_evidence),
        removed_memory_ids=tuple(removed_memory),
        freed_tokens=freed,
        projected_total=current_total - freed,
    )


def plan_degraded_truncation(
    *,
    blocks: Sequence[TranscriptBlock],
    evidence: Sequence[EvidenceItem],
    current_total: int,
    config: CompactConfig,
) -> DegradedPlan:
    """Ordered deterministic truncation used while the breaker is OPEN.

    Step 1 evicts all uncited evidence. Step 2 hard-clips to the last
    degraded_recent_turns blocks plus top-N evidence. Step 3 only flags the
    safe-state notice — the turn must still be answered.
    """
    ordered = sorted(blocks, key=lambda block: block.turn_index)
    target = config.target_ratio * config.budget_tokens

    uncited = [item for item in evidence if not item.cited]
    removed_evidence = [item.evidence_id for item in uncited]
    freed = sum(item.token_count for item in uncited)
    kept_evidence = [item.evidence_id for item in evidence if item.cited]
    kept_blocks = [block.block_id for block in ordered]
    removed_blocks: list[str] = []
    if current_total - freed <= target:
        return DegradedPlan(
            removed_block_ids=(),
            kept_block_ids=tuple(kept_blocks),
            removed_evidence_ids=tuple(removed_evidence),
            kept_evidence_ids=tuple(kept_evidence),
            projected_total=current_total - freed,
            safe_state_notice=False,
            step_reached=1,
        )

    keep_turns = {block.turn_index for block in ordered[-config.degraded_recent_turns :]}
    for block in ordered:
        if block.turn_index not in keep_turns and not block.cited:
            removed_blocks.append(block.block_id)
            freed += block.token_count
    kept_blocks = [block.block_id for block in ordered if block.block_id not in removed_blocks]

    cited = sorted(
        (item for item in evidence if item.cited),
        key=lambda item: item.score,
        reverse=True,
    )
    extra_kept = cited[: config.degraded_top_evidence]
    extra_removed = cited[config.degraded_top_evidence :]
    removed_evidence.extend(item.evidence_id for item in extra_removed)
    freed += sum(item.token_count for item in extra_removed)
    kept_evidence = [item.evidence_id for item in extra_kept]

    projected = current_total - freed
    return DegradedPlan(
        removed_block_ids=tuple(removed_blocks),
        kept_block_ids=tuple(kept_blocks),
        removed_evidence_ids=tuple(removed_evidence),
        kept_evidence_ids=tuple(kept_evidence),
        projected_total=projected,
        safe_state_notice=projected > config.budget_tokens,
        step_reached=3 if projected > config.budget_tokens else 2,
    )
