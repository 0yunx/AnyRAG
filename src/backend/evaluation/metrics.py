"""Deterministic retrieval and citation metrics with auditable counts."""

from dataclasses import asdict, dataclass
from math import log2
from typing import Any, Sequence

from backend.evaluation.dataset import EvaluationDataset, EvidenceSpan

METRIC_SCHEMA_VERSION = "rag-retrieval-v3"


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
    precision_at_k: dict[int, MetricValue]
    ndcg_at_k: dict[int, MetricValue]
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
            "precision_at_k": {
                str(k): asdict(value) for k, value in sorted(self.precision_at_k.items())
            },
            "ndcg_at_k": {
                str(k): asdict(value) for k, value in sorted(self.ndcg_at_k.items())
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


def _unique_relevance(
    retrieved: Sequence[EvidenceSpan], expected: Sequence[EvidenceSpan]
) -> tuple[int, ...]:
    """Assign binary gain while allowing each gold span to contribute once."""
    unmatched = set(range(len(expected)))
    relevance: list[int] = []
    for candidate in retrieved:
        matched = {
            index for index in unmatched if candidate.overlaps(expected[index])
        }
        relevance.append(int(bool(matched)))
        unmatched.difference_update(matched)
    return tuple(relevance)


def _ndcg(relevance: Sequence[int], *, k: int, relevant_total: int) -> float:
    dcg = sum(gain / log2(rank + 1) for rank, gain in enumerate(relevance[:k], start=1))
    ideal_count = min(k, relevant_total)
    idcg = sum(1 / log2(rank + 1) for rank in range(1, ideal_count + 1))
    return dcg / idcg if idcg else 0.0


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
    precision_totals = {k: 0.0 for k in k_values}
    ndcg_totals = {k: 0.0 for k in k_values}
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
        relevance = _unique_relevance(observation.retrieved, case.evidence)
        for k in k_values:
            hit_count = sum(
                any(retrieved.overlaps(gold) for retrieved in observation.retrieved[:k])
                for gold in case.evidence
            )
            recall_totals[k] += hit_count / len(case.evidence)
            precision_totals[k] += sum(relevance[:k]) / k
            ndcg_totals[k] += _ndcg(
                relevance,
                k=k,
                relevant_total=len(case.evidence),
            )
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
        precision_at_k={
            k: _metric(total, len(answerable)) for k, total in precision_totals.items()
        },
        ndcg_at_k={k: _metric(total, len(answerable)) for k, total in ndcg_totals.items()},
        mrr=_metric(reciprocal_rank_total, len(answerable)),
        no_result_rate=_metric(no_result_count, len(dataset.cases)),
        no_result_accuracy=_metric(no_result_correct, len(dataset.cases)),
        citation_correctness=_metric(citation_score_total, len(answerable)),
    )
