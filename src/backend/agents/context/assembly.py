"""Cache-aware context layout.

Fixed order: [static prefix][state snapshot][append-only transcript][input].
Breakpoints mark where a provider cache checkpoint is worth placing. The
snapshot only bumps its version when material content changes, because a bump
invalidates the cached transcript tail exactly once.
"""

import hashlib
import json
from dataclasses import dataclass
from typing import Sequence

from backend.agents.context.ledger import TokenCounter, count_tokens
from backend.agents.context.models import StateSnapshot

SEGMENT_ORDER = ("static_prefix", "state_snapshot", "transcript", "current_input")


@dataclass(frozen=True)
class Segment:
    name: str
    text: str
    breakpoint_after: bool = False


@dataclass(frozen=True)
class AssembledContext:
    segments: tuple[Segment, ...]
    snapshot_version: int

    def texts(self) -> tuple[str, ...]:
        return tuple(segment.text for segment in self.segments)


def _snapshot_hash(goal: str, pinned_render: tuple[str, ...], timeline_pointer: str) -> str:
    payload = json.dumps(
        {"goal": goal, "pinned": list(pinned_render), "timeline": timeline_pointer},
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def render_snapshot_text(
    *, goal: str, pinned_render: Sequence[str], timeline_pointer: str
) -> str:
    """Deterministic rendering; no timestamps or request ids allowed here."""
    lines = ["[GOAL]", goal or "(none)", "[PINNED MEMORY]"]
    lines.extend(f"- {line}" for line in pinned_render)
    lines.extend(["[ARCHIVE TIMELINE]", timeline_pointer or "(empty)"])
    return "\n".join(lines)


def build_snapshot(
    *,
    goal: str,
    pinned_render: Sequence[str] = (),
    timeline_pointer: str = "",
    prev: StateSnapshot | None = None,
    counter: TokenCounter = count_tokens,
) -> StateSnapshot:
    """Bump the version only on material change; otherwise reuse prev verbatim."""
    pinned = tuple(pinned_render)
    digest = _snapshot_hash(goal, pinned, timeline_pointer)
    if prev is not None and prev.content_hash == digest:
        return prev
    text = render_snapshot_text(goal=goal, pinned_render=pinned, timeline_pointer=timeline_pointer)
    return StateSnapshot(
        version=prev.version + 1 if prev is not None else 1,
        goal=goal,
        pinned_render=pinned,
        timeline_pointer=timeline_pointer,
        text=text,
        content_hash=digest,
        token_count=counter(text),
    )


def assemble(
    *,
    static_prefix: str,
    snapshot: StateSnapshot,
    transcript_text: str,
    current_input: str,
) -> AssembledContext:
    """Build the fixed-order segment list with cache breakpoints."""
    if not static_prefix.strip():
        raise ValueError("static_prefix must not be empty")
    segments = (
        Segment("static_prefix", static_prefix, breakpoint_after=True),
        Segment("state_snapshot", snapshot.text, breakpoint_after=True),
        Segment("transcript", transcript_text, breakpoint_after=True),
        Segment("current_input", current_input, breakpoint_after=False),
    )
    return AssembledContext(segments=segments, snapshot_version=snapshot.version)


def assert_cache_safe_order(segments: Sequence[Segment]) -> None:
    """Guard rail: nothing mutable may land before the transcript segment."""
    names = [segment.name for segment in segments]
    if tuple(names) != SEGMENT_ORDER:
        raise ValueError(f"segment order must be {SEGMENT_ORDER}, got {tuple(names)}")
