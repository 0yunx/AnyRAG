"""Compression failure circuit breaker.

Only deterministic outcomes count as failures; transient LLM errors may retry
in place (max 2, exponential backoff handled by the caller). Three consecutive
failures OPEN the breaker: auto-compaction stops, degraded truncation takes
over. After cooldown one HALF_OPEN trial decides recovery.
"""

from dataclasses import dataclass
from datetime import datetime

from backend.agents.context.models import BreakerState, FailureReason, FailureRecord

RETRYABLE_REASONS: frozenset[FailureReason] = frozenset({"llm_error", "timeout"})


@dataclass(frozen=True)
class BreakerConfig:
    max_consecutive: int = 3
    base_cooldown_sec: float = 1_800.0
    max_cooldown_sec: float = 14_400.0
    max_retries: int = 2


def initial_state(config: BreakerConfig) -> BreakerState:
    return BreakerState(
        status="closed",
        consecutive_failures=0,
        opened_at=None,
        cooldown_sec=config.base_cooldown_sec,
        last_failure=None,
    )


class CircuitBreaker:
    """Mutable wrapper around the immutable BreakerState."""

    def __init__(
        self,
        config: BreakerConfig | None = None,
        state: BreakerState | None = None,
    ) -> None:
        self._config = config or BreakerConfig()
        self._state = state if state is not None else initial_state(self._config)

    @property
    def config(self) -> BreakerConfig:
        return self._config

    @property
    def state(self) -> BreakerState:
        return self._state

    def allow_compaction(self, now: datetime) -> bool:
        """OPEN blocks compaction until cooldown expires, then allows one trial."""
        if self._state.status in ("closed", "half_open"):
            return True
        opened_at = self._state.opened_at
        if opened_at is None:
            return True
        if (now - opened_at).total_seconds() >= self._state.cooldown_sec:
            self._state = BreakerState(
                status="half_open",
                consecutive_failures=self._state.consecutive_failures,
                opened_at=self._state.opened_at,
                cooldown_sec=self._state.cooldown_sec,
                last_failure=self._state.last_failure,
            )
            return True
        return False

    def record_success(self) -> None:
        self._state = BreakerState(
            status="closed",
            consecutive_failures=0,
            opened_at=None,
            cooldown_sec=self._config.base_cooldown_sec,
            last_failure=self._state.last_failure,
        )

    def record_failure(
        self,
        reason: FailureReason,
        *,
        now: datetime,
        turn: int = 0,
        detail: str = "",
    ) -> None:
        record = FailureRecord(reason=reason, detail=detail, turn=turn, at=now)
        if self._state.status == "half_open":
            cooldown = min(self._state.cooldown_sec * 2, self._config.max_cooldown_sec)
            self._state = BreakerState(
                status="open",
                consecutive_failures=self._state.consecutive_failures + 1,
                opened_at=now,
                cooldown_sec=cooldown,
                last_failure=record,
            )
            return
        consecutive = self._state.consecutive_failures + 1
        if self._state.status == "closed" and consecutive >= self._config.max_consecutive:
            self._state = BreakerState(
                status="open",
                consecutive_failures=consecutive,
                opened_at=now,
                cooldown_sec=self._config.base_cooldown_sec,
                last_failure=record,
            )
            return
        self._state = BreakerState(
            status=self._state.status,
            consecutive_failures=consecutive,
            opened_at=self._state.opened_at,
            cooldown_sec=self._state.cooldown_sec,
            last_failure=record,
        )

    def should_retry(self, reason: FailureReason, attempt: int) -> bool:
        """Only transient LLM failures retry; NO_GAIN/INVALID_OUTPUT escalate."""
        return reason in RETRYABLE_REASONS and 0 <= attempt < self._config.max_retries
