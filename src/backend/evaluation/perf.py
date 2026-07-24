"""Offline preparation-path performance baseline for the unified-parser migration.

Measures the pre-migration prep path (``scan_markdown_lines`` →
``clean_markdown`` → ``chunk_markdown``) over the checked-in golden Markdown
corpus using a deterministic char-level ``OffsetTokenizer`` so the baseline is
stable without the BGE model or any network/provider access.

This is an *environment-relative* non-regression harness, not an absolute
ingest-time benchmark: it excludes embedding and vector writes. The comparison
verdict follows ``design.md`` — ingest P95 may not regress by more than 20% and
retrieval P95 by more than 10%. Retrieval P95 is not measurable offline, so the
retrieval check is skipped (with an explicit note) unless a live baseline
provides one.
"""

from __future__ import annotations

import json
import statistics
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from typing import Any

from backend.chunkers.markdown_chunker import TokenizedText, chunk_markdown
from backend.loaders.markdown_source import MarkdownDocument
from backend.preprocess.markdown_cleaner import clean_markdown

PERF_SCHEMA_VERSION = "anyrag-unified-parser-perf-v1"
DEFAULT_ITERATIONS = 20
DEFAULT_MAX_TOKENS = 40
DEFAULT_OVERLAP_TOKENS = 5
INGEST_REGRESSION_PCT = 20
RETRIEVAL_REGRESSION_PCT = 10


@dataclass(frozen=True)
class _OffsetTokenizer:
    model_id: str = "test/offset"
    fingerprint: str = "offset-v1"

    def encode(self, text: str) -> TokenizedText:
        return TokenizedText(
            tuple(range(len(text))),
            tuple((index, index + 1) for index in range(len(text))),
        )


def _golden_corpus() -> tuple[Path, tuple[tuple[str, str], ...]]:
    fixture_dir = (
        Path(__file__).resolve().parents[3]
        / "tests"
        / "backend"
        / "fixtures"
        / "markdown"
    )
    fixtures = tuple(
        (path.name, path.read_text(encoding="utf-8"))
        for path in sorted(fixture_dir.glob("*.md"))
    )
    return fixture_dir, fixtures


def _prep_once(file_name: str, text: str) -> None:
    document = MarkdownDocument(
        document_id=sha256(file_name.encode("utf-8")).hexdigest(),
        file_name=file_name,
        relative_path=file_name,
        content_hash=sha256(text.encode("utf-8")).hexdigest(),
        text=text,
    )
    clean_markdown(text)
    chunk_markdown(
        document=document,
        tokenizer=_OffsetTokenizer(),
        max_tokens=DEFAULT_MAX_TOKENS,
        overlap_tokens=DEFAULT_OVERLAP_TOKENS,
    )


def _percentile(samples: list[float], pct: float) -> float:
    if not samples:
        return 0.0
    ordered = sorted(samples)
    index = max(0, min(len(ordered) - 1, round(len(ordered) * pct / 100) - 1))
    return ordered[index]


def measure_preparation(iterations: int = DEFAULT_ITERATIONS) -> dict[str, Any]:
    """Time the prep path over the golden corpus and return a baseline document."""
    _fixture_dir, fixtures = _golden_corpus()
    per_document: dict[str, float] = {}
    all_samples: list[float] = []
    for file_name, text in fixtures:
        samples: list[float] = []
        for _ in range(iterations):
            start = time.perf_counter()
            _prep_once(file_name, text)
            samples.append((time.perf_counter() - start) * 1000.0)
        per_document[file_name] = round(_percentile(samples, 95), 4)
        all_samples.extend(samples)
    return {
        "perf_schema_version": PERF_SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "mode": "offline-prep",
        "scope": "scan -> clean -> chunk (excludes embedding/vector write)",
        "tokenizer": "offset-v1 (char-level, deterministic)",
        "corpus": "tests/backend/fixtures/markdown/*.md",
        "iterations": iterations,
        "ingest_p50_ms": round(_percentile(all_samples, 50), 4),
        "ingest_p95_ms": round(_percentile(all_samples, 95), 4),
        "ingest_mean_ms": round(statistics.mean(all_samples), 4) if all_samples else 0.0,
        "per_document_p95_ms": per_document,
        "retrieval_p95_ms": None,
        "retrieval_note": (
            "Retrieval P95 is not measurable offline; populate from a live index run."
        ),
    }


def compare_perf(
    *,
    baseline: dict[str, Any],
    current: dict[str, Any],
    ingest_regression_pct: int = INGEST_REGRESSION_PCT,
    retrieval_regression_pct: int = RETRIEVAL_REGRESSION_PCT,
) -> dict[str, Any]:
    if baseline.get("perf_schema_version") != PERF_SCHEMA_VERSION:
        raise ValueError("Perf baseline schema does not match the current schema.")
    verdicts: dict[str, Any] = {}
    regressed = False

    def _check(name: str, threshold_pct: int) -> None:
        nonlocal regressed
        before = baseline.get(name)
        after = current.get(name)
        if before is None or after is None:
            verdicts[name] = {
                "baseline": before,
                "current": after,
                "verdict": "skipped",
                "reason": "baseline or current value missing",
            }
            return
        relative = (after - before) / before * 100.0 if before else 0.0
        if relative > threshold_pct:
            verdict = "regressed"
            regressed = True
        elif relative < -threshold_pct:
            verdict = "improved"
        else:
            verdict = "unchanged"
        verdicts[name] = {
            "baseline": before,
            "current": after,
            "relative_pct": round(relative, 4),
            "threshold_pct": threshold_pct,
            "verdict": verdict,
        }

    _check("ingest_p95_ms", ingest_regression_pct)
    _check("retrieval_p95_ms", retrieval_regression_pct)
    return {"comparison": verdicts, "regressed": regressed}


def read_perf(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError("Perf baseline is unavailable or invalid.") from error
    if not isinstance(value, dict):
        raise ValueError("Perf baseline must be a JSON object.")
    return value


def write_perf(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

