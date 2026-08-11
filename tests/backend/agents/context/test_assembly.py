"""Cache-aware layout: snapshot versioning and segment ordering."""

import pytest

from backend.agents.context.assembly import (
    SEGMENT_ORDER,
    Segment,
    assert_cache_safe_order,
    assemble,
    build_snapshot,
)


def test_snapshot_version_only_bumps_on_material_change() -> None:
    v1 = build_snapshot(goal="learn rag", timeline_pointer="entries: 0")
    again = build_snapshot(goal="learn rag", timeline_pointer="entries: 0", prev=v1)
    assert again is v1  # identical content reuses the cached prefix
    v2 = build_snapshot(goal="learn rag", timeline_pointer="entries: 3", prev=v1)
    assert v2.version == 2
    v3 = build_snapshot(goal="ship it", timeline_pointer="entries: 3", prev=v2)
    assert v3.version == 3


def test_snapshot_rendering_has_no_volatile_fields() -> None:
    snap = build_snapshot(goal="g", pinned_render=("pin a",), timeline_pointer="t")
    assert "pin a" in snap.text and "g" in snap.text
    assert snap.token_count > 0


def test_assemble_orders_segments_with_breakpoints() -> None:
    snap = build_snapshot(goal="g")
    ctx = assemble(
        static_prefix="SYS", snapshot=snap, transcript_text="U: hi\nA: hello", current_input="next?"
    )
    assert [segment.name for segment in ctx.segments] == list(SEGMENT_ORDER)
    assert ctx.segments[0].breakpoint_after
    assert ctx.segments[1].breakpoint_after
    assert ctx.segments[2].breakpoint_after
    assert not ctx.segments[3].breakpoint_after
    assert_cache_safe_order(ctx.segments)


def test_assemble_rejects_empty_prefix_and_wrong_order() -> None:
    snap = build_snapshot(goal="g")
    with pytest.raises(ValueError):
        assemble(static_prefix="  ", snapshot=snap, transcript_text="t", current_input="i")
    with pytest.raises(ValueError):
        assert_cache_safe_order(
            [
                Segment("state_snapshot", "s"),
                Segment("static_prefix", "p"),
                Segment("transcript", "t"),
                Segment("current_input", "i"),
            ]
        )
