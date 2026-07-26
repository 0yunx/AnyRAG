"""Deterministic retrieval and citation metrics with auditable counts."""

from dataclasses import asdict, dataclass
from typing import Any, Sequence

from backend.evaluation.dataset import EvaluationDataset, EvidenceSpan

METRIC_SCHEMA_VERSION = "rag-retrieval-v2"


@dataclass(frozen=True)
class CaseObservation:
    case_id: str
    retrieved: tuple[EvidenceSpan, ...]
    citations: tuple[EvidenceSpan, ...]
    no_result: bool
    response: str = ""
    retrieved_contexts: tuple[str, ...] = ()


@dataclass(frozen=True)
class MetricValue:
    value: float | None
    numerator: float
    denominator: int


@dataclass(frozen=True)
class EvaluationSummary:
    metric_schema_version: str
    recall_at_k: dict[int, MetricValue]
    mrr: MetricValue
    no_result_rate: MetricValue
    no_result_accuracy: MetricValue
    citation_correctness: MetricValue

    def to_dict(self) -> dict[str, Any]:
        return {
            "metric_schema_version": self.metric_schema_version,
            "recall_at_k": {
                str(k): asdict(value) for k, value in sorted(self.recall_at_k.items())
            },
            "mrr": asdict(self.mrr),
            "no_result_rate": asdict(self.no_result_rate),
            "no_result_accuracy": asdict(self.no_result_accuracy),
            "citation_correctness": asdict(self.citation_correctness),
        }


def _metric(numerator: float, denominator: int) -> MetricValue:
    return MetricValue(
        value=(numerator / denominator if denominator else None),
        numerator=numerator,
        denominator=denominator,
    )


def _hits(span: EvidenceSpan, expected: Sequence[EvidenceSpan]) -> bool:
    return any(span.overlaps(gold) for gold in expected)


def evaluate_cases(
    dataset: EvaluationDataset,
    observations: Sequence[CaseObservation],
    *,
    k_values: tuple[int, ...] = (1, 3, 5),
) -> EvaluationSummary:
    if any(k < 1 for k in k_values) or len(set(k_values)) != len(k_values):
        raise ValueError("Recall K values must be unique positive integers.")
    by_id = {observation.case_id: observation for observation in observations}
    expected_ids = {case.case_id for case in dataset.cases}
    if set(by_id) != expected_ids or len(by_id) != len(observations):
        raise ValueError("Observations must match every dataset case exactly once.")

    answerable = [case for case in dataset.cases if not case.expected_no_result]
    recall_totals = {k: 0.0 for k in k_values}
    reciprocal_rank_total = 0.0
    citation_score_total = 0.0
    no_result_count = 0
    no_result_correct = 0
    for case in dataset.cases:
        observation = by_id[case.case_id]
        no_result_count += int(observation.no_result)
        no_result_correct += int(observation.no_result == case.expected_no_result)
        if case.expected_no_result:
            continue
        for k in k_values:
            hit_count = sum(
                any(retrieved.overlaps(gold) for retrieved in observation.retrieved[:k])
                for gold in case.evidence
            )
            recall_totals[k] += hit_count / len(case.evidence)
        first_rank = next(
            (
                rank
                for rank, retrieved in enumerate(observation.retrieved, start=1)
                if _hits(retrieved, case.evidence)
            ),
            None,
        )
        reciprocal_rank_total += 0.0 if first_rank is None else 1 / first_rank
        citation_score_total += (
            sum(_hits(citation, case.evidence) for citation in observation.citations)
            / len(observation.citations)
            if observation.citations
            else 0.0
        )

    return EvaluationSummary(
        metric_schema_version=METRIC_SCHEMA_VERSION,
        recall_at_k={k: _metric(total, len(answerable)) for k, total in recall_totals.items()},
        mrr=_metric(reciprocal_rank_total, len(answerable)),
        no_result_rate=_metric(no_result_count, len(dataset.cases)),
        no_result_accuracy=_metric(no_result_correct, len(dataset.cases)),
        citation_correctness=_metric(citation_score_total, len(answerable)),
    )
