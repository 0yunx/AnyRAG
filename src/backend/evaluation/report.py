"""Stable evaluation result serialization and baseline comparison."""

from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
from typing import Any

from backend.evaluation.dataset import EvaluationDataset
from backend.evaluation.metrics import CaseObservation, EvaluationSummary

RESULT_SCHEMA_VERSION = "anyrag-evaluation-result-v3"


def _git_metadata(workspace_root: Path) -> dict[str, object]:
    def run(*args: str) -> str:
        completed = subprocess.run(
            ["git", *args],
            cwd=workspace_root,
            capture_output=True,
            check=False,
            encoding="utf-8",
        )
        return completed.stdout.strip() if completed.returncode == 0 else "unknown"

    return {
        "revision": run("rev-parse", "HEAD"),
        "dirty": bool(run("status", "--short")),
    }


def build_result(
    *,
    workspace_root: Path,
    dataset: EvaluationDataset,
    observations: tuple[CaseObservation, ...],
    summary: EvaluationSummary,
    mode: str,
    configuration: dict[str, object],
    ragas_scores: dict[str, float] | None = None,
    evaluator_model: str | None = None,
) -> dict[str, Any]:
    return {
        "result_schema_version": RESULT_SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "mode": mode,
        "dataset": {"version": dataset.version, "hash": dataset.content_hash},
        "git": _git_metadata(workspace_root),
        "configuration": configuration,
        "metrics": summary.to_dict(),
        "ragas": (
            {"model": evaluator_model, "scores": ragas_scores}
            if ragas_scores is not None
            else None
        ),
        "cases": [
            {
                "case_id": observation.case_id,
                "no_result": observation.no_result,
                "retrieved": [span.__dict__ for span in observation.retrieved],
                "citations": [span.__dict__ for span in observation.citations],
            }
            for observation in observations
        ],
    }


def _metric_values(result: dict[str, Any]) -> dict[str, float | None]:
    metrics = result["metrics"]
    values = {
        f"recall@{k}": item["value"] for k, item in metrics["recall_at_k"].items()
    }
    values.update(
        {f"precision@{k}": item["value"] for k, item in metrics["precision_at_k"].items()}
    )
    values.update({f"ndcg@{k}": item["value"] for k, item in metrics["ndcg_at_k"].items()})
    for name in ("mrr", "no_result_rate", "no_result_accuracy", "citation_correctness"):
        values[name] = metrics[name]["value"]
    return values


def compare_results(
    *, baseline: dict[str, Any], current: dict[str, Any]
) -> dict[str, dict[str, float | str | None]]:
    if baseline.get("result_schema_version") != current.get("result_schema_version"):
        raise ValueError("Baseline result schema does not match the current result.")
    if baseline.get("dataset") != current.get("dataset"):
        raise ValueError("Baseline dataset version/hash does not match the current result.")
    baseline_metrics = baseline.get("metrics", {})
    current_metrics = current.get("metrics", {})
    if baseline_metrics.get("metric_schema_version") != current_metrics.get(
        "metric_schema_version"
    ):
        raise ValueError("Baseline metric schema does not match the current result.")
    before = _metric_values(baseline)
    after = _metric_values(current)
    comparison: dict[str, dict[str, float | str | None]] = {}
    for name, current_value in after.items():
        baseline_value = before.get(name)
        delta = (
            None
            if baseline_value is None or current_value is None
            else current_value - baseline_value
        )
        if delta is None or abs(delta) < 1e-12:
            verdict = "unchanged"
        elif name == "no_result_rate":
            verdict = "increased" if delta > 0 else "decreased"
        else:
            verdict = "improved" if delta > 0 else "regressed"
        comparison[name] = {
            "baseline": baseline_value,
            "current": current_value,
            "delta": delta,
            "verdict": verdict,
        }
    return comparison


def read_result(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError("Evaluation baseline is unavailable or invalid.") from error
    if not isinstance(value, dict):
        raise ValueError("Evaluation baseline must be a JSON object.")
    return value
