"""Unit tests for the offline preparation-path perf baseline harness."""

from __future__ import annotations

import pytest

from backend.evaluation.perf import (
    PERF_SCHEMA_VERSION,
    compare_perf,
    measure_preparation,
)


def test_measure_preparation_returns_schema_with_corpus_samples() -> None:
    result = measure_preparation(iterations=2)
    assert result["perf_schema_version"] == PERF_SCHEMA_VERSION
    assert result["mode"] == "offline-prep"
    assert result["iterations"] == 2
    assert result["retrieval_reference_p95_ms"] >= 0.0
    assert result["retrieval_p95_ms"] >= 0.0
    # The golden corpus is checked in; each fixture must produce a P95 sample.
    assert result["per_document_p95_ms"], "golden corpus should not be empty"
    assert all(value >= 0.0 for value in result["per_document_p95_ms"].values())
    assert result["ingest_p95_ms"] >= 0.0
    assert set(result["format_ingest_p95_ms"]) == {"pdf", "csv"}
    assert all(value >= 0.0 for value in result["format_ingest_p95_ms"].values())


def test_compare_perf_uses_same_run_retrieval_reference_when_baseline_lacks_it() -> None:
    baseline = {
        "perf_schema_version": PERF_SCHEMA_VERSION,
        "ingest_p95_ms": 1.0,
        "retrieval_p95_ms": None,
    }
    current = {
        "perf_schema_version": PERF_SCHEMA_VERSION,
        "ingest_p95_ms": 1.1,  # +10%, within the 20% threshold
        "retrieval_reference_p95_ms": 2.0,
        "retrieval_p95_ms": 2.1,
    }
    comparison = compare_perf(
        baseline=baseline, current=current, ingest_regression_pct=20, retrieval_regression_pct=10
    )
    assert comparison["regressed"] is False
    assert comparison["comparison"]["ingest_p95_ms"]["verdict"] == "unchanged"
    retrieval = comparison["comparison"]["retrieval_p95_ms"]
    assert retrieval["verdict"] == "unchanged"
    assert retrieval["reference"] == "same-run legacy document-pointer retrieval"


def test_compare_perf_flags_ingest_regression_over_threshold() -> None:
    baseline = {
        "perf_schema_version": PERF_SCHEMA_VERSION,
        "ingest_p95_ms": 1.0,
        "retrieval_p95_ms": None,
    }
    current = {
        "perf_schema_version": PERF_SCHEMA_VERSION,
        "ingest_p95_ms": 1.5,  # +50%, over the 20% threshold
        "retrieval_p95_ms": None,
    }
    comparison = compare_perf(baseline=baseline, current=current)
    assert comparison["regressed"] is True
    assert comparison["comparison"]["ingest_p95_ms"]["verdict"] == "regressed"


def test_compare_perf_rejects_schema_mismatch() -> None:
    with pytest.raises(ValueError):
        compare_perf(
            baseline={"perf_schema_version": "other"},
            current={"perf_schema_version": PERF_SCHEMA_VERSION},
        )
