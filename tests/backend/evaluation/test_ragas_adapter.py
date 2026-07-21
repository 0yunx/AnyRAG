"""The pinned Ragas package loads through the isolated upstream compatibility layer."""

import asyncio
from importlib.util import find_spec
from types import SimpleNamespace

import pytest

from backend.evaluation.dataset import EvaluationCase, EvaluationDataset, EvidenceSpan
from backend.evaluation.metrics import CaseObservation
from backend.evaluation.ragas_adapter import (
    RagasEvaluationError,
    evaluate_with_ragas,
    ragas_import_smoke,
)
import backend.evaluation.ragas_adapter as adapter_module

_RAGAS_INSTALLED = find_spec("ragas") is not None


@pytest.mark.skipif(not _RAGAS_INSTALLED, reason="evaluation extra is not installed")
def test_ragas_import_smoke() -> None:
    assert ragas_import_smoke() == "0.4.3"


@pytest.mark.skipif(not _RAGAS_INSTALLED, reason="evaluation extra is not installed")
def test_ragas_adapter_uses_explicit_context_and_response(monkeypatch) -> None:
    ragas_import_smoke()
    metrics_module = adapter_module.importlib.import_module("ragas.metrics.collections")
    llms_module = adapter_module.importlib.import_module("ragas.llms")
    calls: list[dict[str, object]] = []

    class Metric:
        def __init__(self, *, llm: object) -> None:
            assert llm == "fake-llm"

        async def ascore(self, **kwargs: object) -> SimpleNamespace:
            calls.append(kwargs)
            return SimpleNamespace(value=0.75)

    monkeypatch.setattr(metrics_module, "ContextPrecisionWithReference", Metric)
    monkeypatch.setattr(metrics_module, "Faithfulness", Metric)
    monkeypatch.setattr(llms_module, "llm_factory", lambda *_args, **_kwargs: "fake-llm")
    dataset = EvaluationDataset(
        "v1",
        "hash",
        (
            EvaluationCase(
                "case",
                "question",
                "direct",
                False,
                "reference",
                (EvidenceSpan("guide.md", 0, 10),),
            ),
        ),
    )
    observations = (
        CaseObservation(
            "case",
            (EvidenceSpan("guide.md", 0, 10),),
            (EvidenceSpan("guide.md", 0, 10),),
            False,
            response="answer",
            retrieved_contexts=("context",),
        ),
    )

    scores = asyncio.run(
        evaluate_with_ragas(
            dataset=dataset,
            observations=observations,
            api_key="test-key",
            base_url="https://example.com/v1",
            model="test-model",
        )
    )

    assert scores == {
        "context_precision_with_reference": 0.75,
        "faithfulness": 0.75,
        "scored_cases": 1.0,
    }
    assert calls == [
        {
            "user_input": "question",
            "reference": "reference",
            "retrieved_contexts": ["context"],
        },
        {
            "user_input": "question",
            "response": "answer",
            "retrieved_contexts": ["context"],
        },
    ]


def test_missing_ragas_dependency_is_wrapped_as_evaluation_error(monkeypatch) -> None:
    def missing_dependency() -> None:
        raise ModuleNotFoundError("ragas")

    monkeypatch.setattr(adapter_module, "_install_vertex_import_compatibility", missing_dependency)

    with pytest.raises(RagasEvaluationError, match="initialization failed"):
        asyncio.run(
            evaluate_with_ragas(
                dataset=EvaluationDataset("v1", "hash", ()),
                observations=(),
                api_key="test-key",
                base_url="https://example.com/v1",
                model="test-model",
            )
        )
