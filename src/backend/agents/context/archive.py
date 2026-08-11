"""Git-log style archive chain: build, verify, rollup decisions.

Entries are immutable and hash-chained (`prev_hash` = parent commit). Rollups
are additive checkpoints; originals stay, covered entries only get marked.
Nothing here touches storage — persistence lives behind ArchiveStore ports.
"""

import hashlib
import json
from collections.abc import Mapping, Sequence
from datetime import datetime

from backend.agents.context.models import ArchiveEntry, ArchiveRollup, ChunkRef

GENESIS_HASH = "0" * 64
ENTRY_TOKEN_LIMIT = 350
ROLLUP_ENTRY_THRESHOLD = 20


def _canonical(payload: Mapping[str, object]) -> str:
    return json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _hash_payload(payload: Mapping[str, object]) -> str:
    return hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()


def _entry_payload(
    *,
    session_id: str,
    seq: int,
    turn_start: int,
    turn_end: int,
    prev_hash: str,
    created_at: datetime,
    goal_delta: str | None,
    completed: tuple[str, ...],
    decisions: tuple[str, ...],
    facts: tuple[str, ...],
    open_questions: tuple[str, ...],
    references: tuple[ChunkRef, ...],
) -> dict[str, object]:
    return {
        "session_id": session_id,
        "seq": seq,
        "turn_start": turn_start,
        "turn_end": turn_end,
        "prev_hash": prev_hash,
        "created_at": created_at.isoformat(),
        "goal_delta": goal_delta,
        "completed": list(completed),
        "decisions": list(decisions),
        "facts": list(facts),
        "open_questions": list(open_questions),
        "references": [
            {
                "document_id": ref.document_id,
                "chunk_id": ref.chunk_id,
                "source_path": ref.source_path,
                "quote": ref.quote,
            }
            for ref in references
        ],
    }


def build_entry(
    *,
    session_id: str,
    turn_start: int,
    turn_end: int,
    goal_delta: str | None,
    completed: Sequence[str] = (),
    decisions: Sequence[str] = (),
    facts: Sequence[str] = (),
    open_questions: Sequence[str] = (),
    references: Sequence[ChunkRef] = (),
    token_count: int,
    prev: ArchiveEntry | None,
    now: datetime,
) -> ArchiveEntry:
    """Append the next entry. seq and prev_hash derive from the chain tip."""
    if turn_end < turn_start:
        raise ValueError("turn_end must be >= turn_start")
    if token_count > ENTRY_TOKEN_LIMIT:
        raise ValueError(f"entry body exceeds {ENTRY_TOKEN_LIMIT} tokens")
    seq = prev.seq + 1 if prev is not None else 0
    prev_hash = prev.content_hash if prev is not None else GENESIS_HASH
    payload = _entry_payload(
        session_id=session_id,
        seq=seq,
        turn_start=turn_start,
        turn_end=turn_end,
        prev_hash=prev_hash,
        created_at=now,
        goal_delta=goal_delta,
        completed=tuple(completed),
        decisions=tuple(decisions),
        facts=tuple(facts),
        open_questions=tuple(open_questions),
        references=tuple(references),
    )
    content_hash = _hash_payload(payload)
    return ArchiveEntry(
        archive_id=f"{session_id}-a{seq}-{content_hash[:12]}",
        session_id=session_id,
        seq=seq,
        turn_start=turn_start,
        turn_end=turn_end,
        prev_hash=prev_hash,
        content_hash=content_hash,
        created_at=now,
        goal_delta=goal_delta,
        completed=tuple(completed),
        decisions=tuple(decisions),
        facts=tuple(facts),
        open_questions=tuple(open_questions),
        references=tuple(references),
        token_count=token_count,
    )


def entry_integrity_ok(entry: ArchiveEntry) -> bool:
    """Recompute the content hash from the entry fields."""
    payload = _entry_payload(
        session_id=entry.session_id,
        seq=entry.seq,
        turn_start=entry.turn_start,
        turn_end=entry.turn_end,
        prev_hash=entry.prev_hash,
        created_at=entry.created_at,
        goal_delta=entry.goal_delta,
        completed=entry.completed,
        decisions=entry.decisions,
        facts=entry.facts,
        open_questions=entry.open_questions,
        references=entry.references,
    )
    return _hash_payload(payload) == entry.content_hash


def verify_chain(entries: Sequence[ArchiveEntry]) -> bool:
    """Check monotonic seq from 0, prev_hash linkage, and content integrity."""
    expected_seq = 0
    expected_prev = GENESIS_HASH
    for entry in entries:
        if entry.seq != expected_seq or entry.prev_hash != expected_prev:
            return False
        if not entry_integrity_ok(entry):
            return False
        expected_seq += 1
        expected_prev = entry.content_hash
    return True


def unrolled(entries: Sequence[ArchiveEntry]) -> list[ArchiveEntry]:
    return [entry for entry in entries if entry.superseded_by_rollup is None]


def needs_rollup(
    entries: Sequence[ArchiveEntry],
    *,
    budget_tokens: int,
    entry_threshold: int = ROLLUP_ENTRY_THRESHOLD,
) -> bool:
    """Roll up when too many live entries accumulate or they outgrow the budget."""
    live = unrolled(entries)
    if len(live) >= entry_threshold:
        return True
    return sum(entry.token_count for entry in live) > budget_tokens


def build_rollup(
    *,
    session_id: str,
    covered: Sequence[ArchiveEntry],
    goal_summary: str,
    completed: Sequence[str] = (),
    decisions: Sequence[str] = (),
    facts: Sequence[str] = (),
    open_questions: Sequence[str] = (),
    references: Sequence[ChunkRef] = (),
    token_count: int,
    now: datetime,
) -> ArchiveRollup:
    """Condense a contiguous covered range; prev_hash chains to the last entry."""
    if not covered:
        raise ValueError("a rollup must cover at least one entry")
    seqs = [entry.seq for entry in covered]
    if seqs != list(range(seqs[0], seqs[0] + len(seqs))):
        raise ValueError("rollup range must be contiguous")
    prev_hash = covered[-1].content_hash
    payload: dict[str, object] = {
        "session_id": session_id,
        "first_seq": seqs[0],
        "last_seq": seqs[-1],
        "prev_hash": prev_hash,
        "created_at": now.isoformat(),
        "goal_summary": goal_summary,
        "completed": list(completed),
        "decisions": list(decisions),
        "facts": list(facts),
        "open_questions": list(open_questions),
    }
    content_hash = _hash_payload(payload)
    return ArchiveRollup(
        rollup_id=f"{session_id}-r{seqs[0]}-{seqs[-1]}-{content_hash[:12]}",
        session_id=session_id,
        first_seq=seqs[0],
        last_seq=seqs[-1],
        prev_hash=prev_hash,
        content_hash=content_hash,
        created_at=now,
        goal_summary=goal_summary,
        completed=tuple(completed),
        decisions=tuple(decisions),
        facts=tuple(facts),
        open_questions=tuple(open_questions),
        references=tuple(references),
        token_count=token_count,
    )
