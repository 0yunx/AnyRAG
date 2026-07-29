"""Command-line entry point for reproducible RAG evaluation."""

import argparse
import asyncio
import json
from pathlib import Path
import sys
from typing import Any

from backend.core.contracts import CHUNKING_POLICY_VERSION, MVP_EMBEDDING_MODEL
from backend.evaluation.dataset import EvaluationDataError, load_dataset
from backend.evaluation.metrics import evaluate_cases
from backend.evaluation.perf import (
    PERF_SCHEMA_VERSION,
    compare_perf,
    measure_preparation,
    read_perf,
    write_perf,
)
from backend.evaluation.report import build_result, compare_results, read_result
from backend.evaluation.runner import (
    EVALUATION_PROFILES,
    EvaluationRunError,
    LocalApiEvaluationClient,
    load_fixture_observations,
)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m backend.evaluation")
    subparsers = parser.add_subparsers(dest="command", required=True)
    run = subparsers.add_parser("run", help="Run and optionally compare one evaluation set.")
    mode = run.add_mutually_exclusive_group(required=True)
    mode.add_argument("--fixture", action="store_true", help="Use checked-in observations.")
    mode.add_argument("--base-url", help="Running local AnyRAG API base URL.")
    run.add_argument("--dataset", type=Path, default=Path("evals/datasets/rag-v1.jsonl"))
    run.add_argument("--fixture-observations", type=Path)
    run.add_argument("--output", type=Path)
    run.add_argument("--baseline", type=Path)
    run.add_argument("--save-baseline", type=Path)
    run.add_argument("--ragas", action="store_true")
    run.add_argument(
        "--profile",
        choices=EVALUATION_PROFILES,
        default="hybrid-mix-rerank",
        help="Retrieval ranking profile to evaluate.",
    )
    perf = subparsers.add_parser(
        "perf", help="Measure the offline preparation path and compare to a baseline."
    )
    perf_target = perf.add_mutually_exclusive_group(required=True)
    perf_target.add_argument(
        "--save-baseline", type=Path, help="Write a new perf baseline JSON file."
    )
    perf_target.add_argument("--baseline", type=Path, help="Compare against an existing baseline.")
    perf.add_argument("--iterations", type=int, default=20)
    perf.add_argument(
        "--ingest-p95",
        type=int,
        default=20,
        help="Allowed ingest P95 regression percent (default 20).",
    )
    perf.add_argument(
        "--retrieval-p95",
        type=int,
        default=10,
        help="Allowed retrieval P95 regression percent (default 10).",
    )
    perf.add_argument("--output", type=Path)
    return parser


def _write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _run(args: argparse.Namespace) -> dict[str, Any]:
    workspace_root = Path.cwd().resolve()
    dataset_path = args.dataset.resolve()
    dataset = load_dataset(dataset_path, workspace_root=workspace_root)
    if args.fixture:
        fixture_path = args.fixture_observations or (
            workspace_root / "evals" / "fixtures" / f"{dataset.version}-observations.jsonl"
        )
        observations = load_fixture_observations(
            fixture_path,
            dataset=dataset,
            workspace_root=workspace_root,
        )
        mode = "fixture"
        configuration: dict[str, object] = {
            "embedding_model": MVP_EMBEDDING_MODEL,
            "chunking_policy_version": CHUNKING_POLICY_VERSION,
            "reranker_model": "fixture",
            "similarity_top_k": 5,
            "evaluation_profile": args.profile,
        }
    else:
        client = LocalApiEvaluationClient(
            base_url=args.base_url,
            profile=args.profile,
        )
        observations = client.run(dataset)
        configuration = client.configuration
        mode = "local-api"

    summary = evaluate_cases(dataset, observations)
    ragas_scores = None
    evaluator_model = None
    if args.ragas:
        from backend.composition import load_settings
        from backend.evaluation.ragas_adapter import evaluate_with_ragas

        settings = load_settings()
        evaluator_model = settings.llm.model
        ragas_scores = asyncio.run(
            evaluate_with_ragas(
                dataset=dataset,
                observations=observations,
                api_key=settings.llm.api_key,
                base_url=settings.llm.base_url,
                model=settings.llm.model,
            )
        )
    result = build_result(
        workspace_root=workspace_root,
        dataset=dataset,
        observations=observations,
        summary=summary,
        mode=mode,
        configuration=configuration,
        ragas_scores=ragas_scores,
        evaluator_model=evaluator_model,
    )
    if args.baseline:
        result["comparison"] = compare_results(
            baseline=read_result(args.baseline),
            current=result,
        )
    if args.output:
        _write_json(args.output, result)
    if args.save_baseline:
        _write_json(args.save_baseline, result)
    return result


def _perf(args: argparse.Namespace) -> dict[str, Any]:
    if args.save_baseline is not None:
        result = measure_preparation(iterations=args.iterations)
        write_perf(args.save_baseline, result)
        return result
    baseline = read_perf(args.baseline)
    current = measure_preparation(iterations=args.iterations)
    comparison = compare_perf(
        baseline=baseline,
        current=current,
        ingest_regression_pct=args.ingest_p95,
        retrieval_regression_pct=args.retrieval_p95,
    )
    payload = {
        "perf_schema_version": PERF_SCHEMA_VERSION,
        "baseline": baseline,
        "current": current,
        "comparison": comparison["comparison"],
        "regressed": comparison["regressed"],
    }
    if args.output:
        write_perf(args.output, payload)
    return payload


def main() -> int:
    args = _parser().parse_args()
    try:
        if args.command == "perf":
            result = _perf(args)
        else:
            result = _run(args)
    except (EvaluationDataError, EvaluationRunError, ValueError, RuntimeError) as error:
        print(str(error), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 1 if args.command == "perf" and result.get("regressed") is True else 0


if __name__ == "__main__":
    raise SystemExit(main())
