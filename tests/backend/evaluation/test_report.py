"""Baseline comparison reports direction without failing on regressions."""

from backend.evaluation.report import compare_results
import pytest


def _result(*, recall: float, no_result_rate: float) -> dict[str, object]:
    def metric(value: float) -> dict[str, float | int]:
        return {"value": value, "numerator": value, "denominator": 1}

    return {
        "result_schema_version": "anyrag-evaluation-result-v1",
        "dataset": {"version": "v1", "hash": "hash"},
        "metrics": {
            "metric_schema_version": "rag-retrieval-v1",
            "recall_at_k": {"1": metric(recall)},
            "precision_at_k": {"1": metric(recall)},
            "ndcg_at_k": {"1": metric(recall)},
            "mrr": metric(0.5),
            "no_result_rate": metric(no_result_rate),
            "no_result_accuracy": metric(1.0),
            "citation_correctness": metric(1.0),
        },
    }


def test_comparison_classifies_quality_and_descriptive_metrics() -> None:
    comparison = compare_results(
        baseline=_result(recall=0.8, no_result_rate=0.1),
        current=_result(recall=0.7, no_result_rate=0.2),
    )

    assert comparison["recall@1"]["verdict"] == "regressed"
    assert comparison["recall@1"]["delta"] == pytest.approx(-0.1)
    assert comparison["precision@1"]["verdict"] == "regressed"
    assert comparison["ndcg@1"]["verdict"] == "regressed"
    assert comparison["mrr"]["verdict"] == "unchanged"
    assert comparison["no_result_rate"]["verdict"] == "increased"
