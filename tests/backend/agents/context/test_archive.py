"""Archive chain: hash linkage, integrity, and rollup decisions."""

from datetime import datetime

import pytest

from backend.agents.context.archive import (
    ENTRY_TOKEN_LIMIT,
    build_entry,
    build_rollup,
    needs_rollup,
    verify_chain,
)
from backend.agents.context.models import ArchiveEntry, ChunkRef

NOW = datetime(2026, 8, 8, 12, 0, 0)


def _entry(seq_session: str, turn: int, prev: ArchiveEntry | None, tokens: int = 100):
    return build_entry(
        session_id=seq_session,
        turn_start=turn,
        turn_end=turn,
        goal_delta=None,
        completed=(f"turn {turn} done",),
        facts=("fact",),
        references=(ChunkRef("doc", f"chunk-{turn}", "guide.md", "quote"),),
        token_count=tokens,
        prev=prev,
        now=NOW,
    )


def test_chain_builds_and_verifies() -> None:
    e0 = _entry("s", 0, None)
    e1 = _entry("s", 1, e0)
    e2 = _entry("s", 2, e1)
    assert (e0.seq, e1.seq, e2.seq) == (0, 1, 2)
    assert e1.prev_hash == e0.content_hash
    assert verify_chain([e0, e1, e2])


def test_verify_rejects_tampering_and_gaps() -> None:
    e0 = _entry("s", 0, None)
    e1 = _entry("s", 1, e0)
    tampered = ArchiveEntry(**{**e1.__dict__, "facts": ("forged",)})
    assert not verify_chain([e0, tampered])
    assert not verify_chain([e1])  # seq must start at 0
    e2 = _entry("s", 2, e1)
    assert not verify_chain([e0, e2])  # prev_hash points at the missing e1


def test_needs_rollup_by_count_and_by_budget() -> None:
    entries: list[ArchiveEntry] = []
    prev = None
    for turn in range(20):
        prev = _entry("s", turn, prev)
        entries.append(prev)
    assert needs_rollup(entries, budget_tokens=1_000_000)  # 20 live entries
    few = entries[:3]
    assert not needs_rollup(few, budget_tokens=1_000_000)
    assert needs_rollup(few, budget_tokens=10)  # 300 > 10 tokens
    covered = [entry.with_rollup("r0") for entry in entries]
    assert not needs_rollup(covered, budget_tokens=1_000_000)


def test_rollup_links_to_chain_tip_and_requires_contiguity() -> None:
    e0 = _entry("s", 0, None)
    e1 = _entry("s", 1, e0)
    e2 = _entry("s", 2, e1)
    rollup = build_rollup(
        session_id="s",
        covered=[e0, e1, e2],
        goal_summary="goal so far",
        completed=("a", "b"),
        token_count=200,
        now=NOW,
    )
    assert rollup.first_seq == 0 and rollup.last_seq == 2
    assert rollup.prev_hash == e2.content_hash
    with pytest.raises(ValueError):
        build_rollup(session_id="s", covered=[e0, e2], goal_summary="g", token_count=1, now=NOW)
    with pytest.raises(ValueError):
        build_rollup(session_id="s", covered=[], goal_summary="g", token_count=1, now=NOW)


def test_entry_limit_constant_is_the_spec_value() -> None:
    assert ENTRY_TOKEN_LIMIT == 350
def test_entry_over_token_limit_is_rejected() -> None:
    with pytest.raises(ValueError):
        _entry("s", 0, None, tokens=ENTRY_TOKEN_LIMIT + 1)
