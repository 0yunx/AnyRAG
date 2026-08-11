"""Circuit breaker: failure counting, cooldown, half-open trial, retry policy."""

from datetime import datetime, timedelta

from backend.agents.context.breaker import BreakerConfig, CircuitBreaker

NOW = datetime(2026, 8, 8, 12, 0, 0)


def _breaker(**overrides) -> CircuitBreaker:
    return CircuitBreaker(BreakerConfig(**overrides))


def test_three_consecutive_failures_open_the_breaker() -> None:
    breaker = _breaker()
    for i in range(2):
        breaker.record_failure("no_gain", now=NOW)
        assert breaker.state.status == "closed"
        assert breaker.state.consecutive_failures == i + 1
    breaker.record_failure("no_gain", now=NOW)
    assert breaker.state.status == "open"
    assert breaker.state.opened_at == NOW


def test_open_blocks_until_cooldown_then_half_open_trial() -> None:
    breaker = _breaker(base_cooldown_sec=60)
    for _ in range(3):
        breaker.record_failure("no_gain", now=NOW)
    assert not breaker.allow_compaction(NOW + timedelta(seconds=30))
    assert breaker.allow_compaction(NOW + timedelta(seconds=61))
    assert breaker.state.status == "half_open"


def test_half_open_success_closes_and_resets() -> None:
    breaker = _breaker(base_cooldown_sec=60)
    for _ in range(3):
        breaker.record_failure("no_gain", now=NOW)
    breaker.allow_compaction(NOW + timedelta(seconds=61))
    breaker.record_success()
    assert breaker.state.status == "closed"
    assert breaker.state.consecutive_failures == 0
    assert breaker.state.cooldown_sec == 60


def test_half_open_failure_reopens_with_doubled_cooldown() -> None:
    breaker = _breaker(base_cooldown_sec=60, max_cooldown_sec=10_000)
    for _ in range(3):
        breaker.record_failure("no_gain", now=NOW)
    later = NOW + timedelta(seconds=61)
    breaker.allow_compaction(later)
    breaker.record_failure("no_gain", now=later)
    assert breaker.state.status == "open"
    assert breaker.state.cooldown_sec == 120
    # Cooldown doubling is capped by max_cooldown_sec.
    breaker.allow_compaction(later + timedelta(seconds=121))
    breaker.record_failure("no_gain", now=later + timedelta(seconds=121))
    assert breaker.state.cooldown_sec == 240


def test_retry_policy_only_covers_transient_reasons() -> None:
    breaker = _breaker(max_retries=2)
    assert breaker.should_retry("llm_error", 0)
    assert breaker.should_retry("timeout", 1)
    assert not breaker.should_retry("timeout", 2)
    assert not breaker.should_retry("no_gain", 0)
    assert not breaker.should_retry("invalid_output", 0)
