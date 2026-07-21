"""Optional Ragas integration isolated from the default evaluation path."""

import importlib
from statistics import fmean
import sys
from types import ModuleType
from typing import Any

from openai import OpenAI

from backend.evaluation.dataset import EvaluationDataset
from backend.evaluation.metrics import CaseObservation


class RagasEvaluationError(RuntimeError):
    """Raised when the explicit semantic evaluation cannot complete."""


def _install_vertex_import_compatibility() -> None:
    """Mirror upstream PR #2769 until Ragas removes optional hard imports."""
    module_name = "langchain_community.chat_models.vertexai"
    try:
        importlib.import_module(module_name)
        return
    except ModuleNotFoundError:
        pass

    class UnavailableChatVertexAI:
        pass

    class UnavailableVertexAI:
        pass

    compatibility_module = ModuleType(module_name)
    compatibility_module.ChatVertexAI = UnavailableChatVertexAI  # type: ignore[attr-defined]
    sys.modules[module_name] = compatibility_module
    community_llms = importlib.import_module("langchain_community.llms")
    setattr(community_llms, "VertexAI", UnavailableVertexAI)


def ragas_import_smoke() -> str:
    _install_vertex_import_compatibility()
    ragas = importlib.import_module("ragas")
    return str(getattr(ragas, "__version__", "unknown"))


async def evaluate_with_ragas(
    *,
    dataset: EvaluationDataset,
    observations: tuple[CaseObservation, ...],
    api_key: str,
    base_url: str,
    model: str,
) -> dict[str, float]:
    try:
        _install_vertex_import_compatibility()
        metrics_module = importlib.import_module("ragas.metrics.collections")
        llms_module = importlib.import_module("ragas.llms")
        context_metric = getattr(metrics_module, "ContextPrecisionWithReference")
        faithfulness_metric = getattr(metrics_module, "Faithfulness")
        llm_factory = getattr(llms_module, "llm_factory")
        llm = llm_factory(
            model,
            provider="openai",
            client=OpenAI(api_key=api_key, base_url=base_url),
        )
        context_precision = context_metric(llm=llm)
        faithfulness = faithfulness_metric(llm=llm)
    except Exception as error:
        raise RagasEvaluationError("Ragas evaluator initialization failed.") from error

    cases = dataset.by_id()
    context_scores: list[float] = []
    faithfulness_scores: list[float] = []
    for observation in observations:
        case = cases[observation.case_id]
        if case.expected_no_result or not observation.retrieved_contexts:
            continue
        try:
            context_result: Any = await context_precision.ascore(
                user_input=case.question,
                reference=case.reference_answer,
                retrieved_contexts=list(observation.retrieved_contexts),
            )
            faithfulness_result: Any = await faithfulness.ascore(
                user_input=case.question,
                response=observation.response,
                retrieved_contexts=list(observation.retrieved_contexts),
            )
            context_scores.append(float(context_result.value))
            faithfulness_scores.append(float(faithfulness_result.value))
        except Exception as error:
            raise RagasEvaluationError(
                f"Ragas metric failed for case {case.case_id}."
            ) from error
    if not context_scores:
        raise RagasEvaluationError("Ragas found no answerable cases with retrieved context.")
    return {
        "context_precision_with_reference": fmean(context_scores),
        "faithfulness": fmean(faithfulness_scores),
        "scored_cases": float(len(context_scores)),
    }
