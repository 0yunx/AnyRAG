"""Routing table: every watermark x breaker x attempted-routes combination."""

from backend.agents.context.breaker import BreakerConfig, CircuitBreaker
from backend.agents.context.controller import route_after_budget
from backend.agents.context.ledger import UsageReport


def _usage(ratio: float) -> UsageReport:
    return UsageReport(budget_tokens=100, total_tokens=int(100 * ratio), bucket_totals={})


def _closed():
    return CircuitBreaker(BreakerConfig()).state


def _open():
    breaker = CircuitBreaker(BreakerConfig())
    from datetime import datetime

    now = datetime(2026, 8, 8, 12, 0, 0)
    for _ in range(3):
        breaker.record_failure("no_gain", now=now)
    return breaker.state


def test_normal_watermarks() -> None:
    assert route_after_budget(
        usage=_usage(0.5), breaker=_closed(), compaction_allowed=True
    ).route == "ok"
    assert route_after_budget(
        usage=_usage(0.75), breaker=_closed(), compaction_allowed=True
    ).route == "advisory"


def test_auto_compact_escalation_l2a_to_rollover_to_l3_to_degraded() -> None:
    base = dict(usage=_usage(0.9), breaker=_closed(), compaction_allowed=True)
    assert route_after_budget(attempted_routes=(), **base).route == "l2a"
    assert route_after_budget(attempted_routes=("l2a",), **base).route == "epoch_rollover"
    assert route_after_budget(
        attempted_routes=("l2a", "epoch_rollover"), **base
    ).route == "l3"
    assert route_after_budget(
        attempted_routes=("l2a", "epoch_rollover", "l3"), **base
    ).route == "degraded"


def test_hard_gate_starts_at_rollover() -> None:
    base = dict(usage=_usage(0.97), breaker=_closed(), compaction_allowed=True)
    assert route_after_budget(attempted_routes=(), **base).route == "epoch_rollover"
    assert route_after_budget(attempted_routes=("epoch_rollover",), **base).route == "l3"


def test_open_breaker_forces_degraded() -> None:
    assert route_after_budget(
        usage=_usage(0.9), breaker=_open(), compaction_allowed=False
    ).route == "degraded"


def test_ok_usage_ignores_breaker() -> None:
    assert route_after_budget(
        usage=_usage(0.2), breaker=_open(), compaction_allowed=False
    ).route == "ok"
