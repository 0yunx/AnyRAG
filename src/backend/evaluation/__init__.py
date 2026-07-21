"""Versioned RAG evaluation datasets, metrics, and runners."""

from backend.evaluation.dataset import EvaluationCase, EvaluationDataset, EvidenceSpan
from backend.evaluation.metrics import CaseObservation, EvaluationSummary, evaluate_cases

__all__ = [
    "CaseObservation",
    "EvaluationCase",
    "EvaluationDataset",
    "EvaluationSummary",
    "EvidenceSpan",
    "evaluate_cases",
]
