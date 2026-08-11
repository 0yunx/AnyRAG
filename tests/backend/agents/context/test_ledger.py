"""Token ledger: incremental accounting and watermark classification."""

import pytest

from backend.agents.context.ledger import (
    TokenLedger,
    classify_usage,
    count_tokens,
)


def test_count_tokens_fallback_is_conservative() -> None:
    assert count_tokens("") == 0
    # 400 chars -> ceil(400 * 1.15 / 4) = 115
    assert count_tokens("x" * 400) == 115


def test_record_replace_remove_and_totals() -> None:
    ledger = TokenLedger(budget_tokens=1_000)
    ledger.record("a", bucket="transcript", content="hello world")
    first = ledger.tokens_for("a")
    assert first > 0
    ledger.record("a", bucket="transcript", content="hello world", tokens=50)
    assert ledger.tokens_for("a") == 50
    ledger.record("b", bucket="evidence", content="chunk", tokens=30)
    assert ledger.total() == 80
    assert ledger.bucket_total("evidence") == 30
    freed = ledger.remove("a", "missing")
    assert freed == 50
    assert ledger.total() == 30


def test_clear_bucket_frees_only_that_bucket() -> None:
    ledger = TokenLedger(budget_tokens=1_000)
    ledger.record("a", bucket="transcript", content="x", tokens=10)
    ledger.record("b", bucket="scratchpad", content="y", tokens=5)
    assert ledger.clear_bucket("scratchpad") == 5
    assert ledger.total() == 10


@pytest.mark.parametrize(
    ("ratio", "expected"),
    [
        (0.0, "ok"),
        (0.69, "ok"),
        (0.70, "advisory"),
        (0.84, "advisory"),
        (0.85, "auto_compact"),
        (0.94, "auto_compact"),
        (0.95, "hard_gate"),
        (1.10, "hard_gate"),
    ],
)
def test_classify_usage_boundaries(ratio: float, expected: str) -> None:
    assert classify_usage(ratio) == expected


def test_report_marks_watermark() -> None:
    ledger = TokenLedger(budget_tokens=100)
    ledger.record("a", bucket="evidence", content="x", tokens=90)
    report = ledger.report()
    assert report.usage_ratio == 0.9
    assert report.watermark == "auto_compact"
    assert report.bucket_totals["evidence"] == 90


def test_zero_budget_is_rejected() -> None:
    with pytest.raises(ValueError):
        TokenLedger(budget_tokens=0)
