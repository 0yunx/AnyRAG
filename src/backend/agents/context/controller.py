"""Deterministic compaction routing from usage + breaker state.

Loop-free by construction: every compaction node appends itself to
`attempted_routes` after running, and the hard gate escalates
l2a -> epoch_rollover -> l3 -> degraded. Degraded always yields a
respondable context, so a turn can never be killed by compression.
"""

from dataclasses import dataclass

from backend.agents.context.ledger import UsageReport
from backend.agents.context.models import BreakerState, CompactionRoute

CompactionPath = str  # one of "l2a", "epoch_rollover", "l3"


@dataclass(frozen=True)
class RouteDecision:
    route: CompactionRoute
    reason: str


def route_after_budget(
    *,
    usage: UsageReport,
    breaker: BreakerState,
    compaction_allowed: bool,
    attempted_routes: tuple[CompactionPath, ...] = (),
) -> RouteDecision:
    """Pick the next action. Pure: every input is explicit and serializable."""
    watermark = usage.watermark
    if watermark == "ok":
        return RouteDecision("ok", "usage below advisory watermark")
    if watermark == "advisory":
        return RouteDecision("advisory", "throttle future injections only")

    if breaker.status == "open" and not compaction_allowed:
        return RouteDecision("degraded", "breaker open: auto-compaction disabled")
    if "l3" in attempted_routes:
        return RouteDecision("degraded", "all compaction paths exhausted this turn")

    if watermark == "auto_compact":
        if "epoch_rollover" in attempted_routes:
            return RouteDecision("l3", "rollover insufficient; LLM compression")
        if "l2a" in attempted_routes:
            return RouteDecision("epoch_rollover", "l2a done; still above target")
        return RouteDecision("l2a", "cache-preserving trims first")

    # hard_gate: rewrite history or go home.
    if "epoch_rollover" in attempted_routes:
        return RouteDecision("l3", "epoch rollover insufficient; LLM compression")
    return RouteDecision("epoch_rollover", "hard gate requires a physical rewrite")
