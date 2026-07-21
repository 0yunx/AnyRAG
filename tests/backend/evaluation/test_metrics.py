"""Metric formulas are hand-checkable and stable across retrieval changes."""

from backend.evaluation.dataset import EvaluationCase, EvaluationDataset, EvidenceSpan
from backend.evaluation.metrics import CaseObservation, evaluate_cases


def test_recall_mrr_no_result_and_citation_formulas() -> None:
    a = EvidenceSpan("a.md", 10, 20)
    b = EvidenceSpan("b.md", 10, 20)
    c = EvidenceSpan("b.md", 30, 40)
    wrong = EvidenceSpan("wrong.md", 0, 10)
    dataset = EvaluationDataset(
        "test",
        "hash",
        (
            EvaluationCase("one", "q1", "direct", False, "a1", (a,)),
            EvaluationCase("two", "q2", "direct", False, "a2", (b, c)),
            EvaluationCase("none", "q3", "direct", True, None, ()),
        ),
    )
    observations = (
        CaseObservation("one", (wrong, a), (a,), False),
        CaseObservation("two", (b,), (b, wrong), False),
        CaseObservation("none", (), (), True),
    )

    summary = evaluate_cases(dataset, observations, k_values=(1, 3))

    assert summary.recall_at_k[1].value == 0.25
    assert summary.recall_at_k[3].value == 0.75
    assert summary.mrr.value == 0.75
    assert summary.no_result_rate.value == 1 / 3
    assert summary.no_result_accuracy.value == 1.0
    assert summary.citation_correctness.value == 0.75
