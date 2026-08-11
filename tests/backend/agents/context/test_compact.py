"""Compaction planners: eviction priority, protected sets, degraded path."""

from datetime import datetime, timedelta

from backend.agents.context.compact import (
    CompactConfig,
    memory_importance,
    plan_degraded_truncation,
    plan_epoch_rollover,
    plan_l2a_trims,
    sufficient_gain,
)
from backend.agents.context.models import EvidenceItem, MemoryItem, TranscriptBlock

NOW = datetime(2026, 8, 8, 12, 0, 0)
CONFIG = CompactConfig(budget_tokens=1_000, recent_turns=2)


def _evidence(eid: str, chunk: str, tokens: int, score: float, cited: bool = False, turn: int = 0):
    return EvidenceItem(
        evidence_id=eid,
        chunk_id=chunk,
        document_id="doc",
        token_count=tokens,
        score=score,
        cited=cited,
        injected_turn=turn,
    )


def _block(turn: int, tokens: int, covered: bool, cited: bool = False) -> TranscriptBlock:
    return TranscriptBlock(
        block_id=f"b{turn}",
        turn_index=turn,
        token_count=tokens,
        message_ids=(f"m{turn}",),
        covered_by_archive=covered,
        cited=cited,
    )


def _memory(mid: str, *, pinned: bool = False, expired: bool = False, confidence: float = 0.5):
    return MemoryItem(
        memory_id=mid,
        scope="session",
        kind="fact",
        content="fact",
        confidence=confidence,
        source_refs=(),
        pinned=pinned,
        created_at=NOW,
        updated_at=NOW,
        expires_at=NOW - timedelta(days=1) if expired else None,
        access_count=1,
        last_accessed_at=NOW,
        token_count=10,
    )


def test_l2a_dedupes_and_drops_low_score_uncited() -> None:
    evidence = [
        _evidence("e1", "c1", 40, 0.9, turn=0),
        _evidence("e2", "c1", 40, 0.7, turn=1),  # duplicate of c1, lower score
        _evidence("e3", "c2", 30, 0.1),  # low score, uncited
        _evidence("e4", "c3", 30, 0.1, cited=True),  # low score but cited: keep
    ]
    plan = plan_l2a_trims(evidence=evidence, config=CONFIG)
    assert set(plan.removed_evidence_ids) == {"e2", "e3"}
    assert plan.freed_tokens == 70
    assert plan.retrieval_budget_scale == 0.7
    assert plan.stop_archive_injection


def test_rollover_protects_recent_and_cited_then_evicts_in_priority_order() -> None:
    blocks = [
        _block(0, 300, covered=True),
        _block(1, 300, covered=True),
        _block(2, 300, covered=False, cited=True),  # cited: protected
        _block(3, 100, covered=False),  # recent window (recent_turns=2)
        _block(4, 100, covered=False),  # recent window
    ]
    evidence = [_evidence("e1", "c1", 10, 0.9)]
    plan = plan_epoch_rollover(
        blocks=blocks,
        evidence=evidence,
        memories=(),
        current_total=1_110,
        config=CONFIG,
        now=NOW,
    )
    # target is 700; removing covered b0+b1 (600) lands at 510 <= 700.
    assert set(plan.removed_block_ids) == {"b0", "b1"}
    assert "b2" in plan.kept_block_ids and "b3" in plan.kept_block_ids
    assert plan.checkpoint_required


def test_rollover_never_removes_pinned_memory_and_drops_expired_first() -> None:
    pinned = _memory("m-pin", pinned=True)
    expired = _memory("m-old", expired=True)
    fresh = _memory("m-new", confidence=0.9)
    blocks = [_block(0, 900, covered=False)]
    plan = plan_epoch_rollover(
        blocks=blocks,
        evidence=(),
        memories=(pinned, expired, fresh),
        current_total=930,
        config=CompactConfig(budget_tokens=1_000, recent_turns=6),
        now=NOW,
    )
    assert "m-pin" not in plan.removed_memory_ids
    assert plan.removed_memory_ids and plan.removed_memory_ids[0] == "m-old"


def test_memory_importance_ordering() -> None:
    pinned = _memory("a", pinned=True)
    expired = _memory("b", expired=True)
    confident = _memory("c", confidence=0.9)
    weak = _memory("d", confidence=0.1)
    scores = [memory_importance(m, NOW) for m in (pinned, expired, confident, weak)]
    assert scores[0] == float("inf")
    assert scores[1] == float("-inf")
    assert scores[2] > scores[3]


def test_sufficient_gain_rules() -> None:
    config = CompactConfig(budget_tokens=1_000, min_gain_ratio=0.15, target_ratio=0.70)
    assert sufficient_gain(before=1_000, after=650, config=config)  # under target
    assert sufficient_gain(before=1_000, after=800, config=config)  # 20% gain
    assert not sufficient_gain(before=1_000, after=900, config=config)  # 10% gain
    assert not sufficient_gain(before=0, after=0, config=config)


def test_degraded_step1_evicts_uncited_evidence_only() -> None:
    blocks = [_block(0, 100, covered=False), _block(1, 100, covered=False)]
    evidence = [_evidence("e1", "c1", 500, 0.9), _evidence("e2", "c2", 10, 0.95, cited=True)]
    plan = plan_degraded_truncation(
        blocks=blocks, evidence=evidence, current_total=710, config=CONFIG
    )
    assert plan.step_reached == 1
    assert plan.removed_evidence_ids == ("e1",)
    assert plan.kept_evidence_ids == ("e2",)
    assert plan.removed_block_ids == ()
    assert not plan.safe_state_notice


def test_degraded_step2_hard_clips_and_step3_flags_notice() -> None:
    blocks = [_block(i, 400, covered=False) for i in range(4)]
    evidence = [_evidence("e1", "c1", 10, 0.9, cited=True)]
    config = CompactConfig(budget_tokens=1_000, degraded_recent_turns=2)
    plan = plan_degraded_truncation(
        blocks=blocks, evidence=evidence, current_total=1_610, config=config
    )
    assert set(plan.kept_block_ids) == {"b2", "b3"}
    assert plan.step_reached == 2
    assert not plan.safe_state_notice

    still_over = plan_degraded_truncation(
        blocks=[_block(0, 2_000, covered=False, cited=True)],
        evidence=(),
        current_total=2_000,
        config=config,
    )
    assert still_over.step_reached == 3
    assert still_over.safe_state_notice
