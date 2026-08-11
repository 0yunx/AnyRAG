"""Incremental token accounting with watermarks.

Item counts are stored at record time (explicit `tokens=` or one estimator
pass) and reused until the item is replaced, so unchanged content is never
re-tokenized. The fallback estimator is deliberately conservative
(chars/4 * 1.15); production injects the provider tokenizer.
"""

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from backend.agents.context.models import Bucket, Watermark

# 128k window minus output reserve (6k), system prompt (2k), safety (4k).
DEFAULT_BUDGET_TOKENS = 116_000

ADVISORY_RATIO = 0.70
AUTO_COMPACT_RATIO = 0.85
HARD_GATE_RATIO = 0.95

TokenCounter = Callable[[str], int]


def count_tokens(text: str) -> int:
    """Conservative fallback estimator; overestimates to stay safe."""
    if not text:
        return 0
    return max(1, math.ceil(len(text) * 1.15 / 4))


def classify_usage(ratio: float) -> Watermark:
    if ratio >= HARD_GATE_RATIO:
        return "hard_gate"
    if ratio >= AUTO_COMPACT_RATIO:
        return "auto_compact"
    if ratio >= ADVISORY_RATIO:
        return "advisory"
    return "ok"


@dataclass(frozen=True)
class UsageReport:
    budget_tokens: int
    total_tokens: int
    bucket_totals: Mapping[str, int]

    @property
    def usage_ratio(self) -> float:
        if self.budget_tokens <= 0:
            return 1.0
        return self.total_tokens / self.budget_tokens

    @property
    def watermark(self) -> Watermark:
        return classify_usage(self.usage_ratio)


@dataclass(frozen=True)
class _LedgerItem:
    bucket: Bucket
    tokens: int


class TokenLedger:
    """Mutable per-session ledger; rebuild or diff cheaply each turn."""

    def __init__(self, budget_tokens: int = DEFAULT_BUDGET_TOKENS) -> None:
        if budget_tokens <= 0:
            raise ValueError("budget_tokens must be positive")
        self._budget = budget_tokens
        self._items: dict[str, _LedgerItem] = {}

    @property
    def budget_tokens(self) -> int:
        return self._budget

    def record(
        self,
        item_id: str,
        *,
        bucket: Bucket,
        content: str,
        tokens: int | None = None,
        counter: TokenCounter = count_tokens,
    ) -> int:
        """Record (or replace) one item; returns the stored token count."""
        stored = tokens if tokens is not None else counter(content)
        if stored < 0:
            raise ValueError("tokens must be >= 0")
        self._items[item_id] = _LedgerItem(bucket, stored)
        return stored

    def remove(self, *item_ids: str) -> int:
        """Drop items and return how many tokens were freed."""
        freed = 0
        for item_id in item_ids:
            item = self._items.pop(item_id, None)
            if item is not None:
                freed += item.tokens
        return freed

    def clear_bucket(self, bucket: Bucket) -> int:
        doomed = [key for key, item in self._items.items() if item.bucket == bucket]
        return self.remove(*doomed)

    def tokens_for(self, item_id: str) -> int:
        item = self._items.get(item_id)
        return item.tokens if item is not None else 0

    def total(self) -> int:
        return sum(item.tokens for item in self._items.values())

    def bucket_total(self, bucket: Bucket) -> int:
        return sum(item.tokens for item in self._items.values() if item.bucket == bucket)

    def report(self) -> UsageReport:
        totals: dict[str, int] = {}
        for item in self._items.values():
            totals[item.bucket] = totals.get(item.bucket, 0) + item.tokens
        return UsageReport(self._budget, self.total(), totals)
