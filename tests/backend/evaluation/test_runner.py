"""The checked-in fixture runner remains offline and complete."""

from io import BytesIO
import json
from pathlib import Path
import pytest

from backend.evaluation.dataset import EvaluationCase, EvaluationDataset, EvidenceSpan, load_dataset
from backend.evaluation.metrics import evaluate_cases
from backend.evaluation.runner import (
    EVALUATION_PROFILES,
    EvaluationRunError,
    LocalApiEvaluationClient,
    load_fixture_observations,
)
import backend.evaluation.runner as runner_module


WORKSPACE = Path(__file__).resolve().parents[3]


def test_fixture_observations_cover_dataset_and_produce_baseline() -> None:
    dataset = load_dataset(
        WORKSPACE / "evals/datasets/rag-v1.jsonl",
        workspace_root=WORKSPACE,
    )
    observations = load_fixture_observations(
        WORKSPACE / "evals/fixtures/rag-v1-observations.jsonl",
        dataset=dataset,
        workspace_root=WORKSPACE,
    )

    summary = evaluate_cases(dataset, observations)

    assert len(observations) == 12
    assert summary.recall_at_k[5].value == 1.0
    assert summary.no_result_rate.value == 1 / 6
    assert observations[-2].retrieved[0].page_numbers == (2,)
    assert observations[-1].retrieved[0].row_numbers == (2,)


def test_local_api_runner_maps_rerank_order_and_answer_citations(monkeypatch) -> None:
    responses = iter(
        (
            {
                "status": "matched",
                "similarity_top_k": 5,
                "candidate_top_k": 20,
                "configuration": {
                    "embedding_model": "BAAI/bge-m3",
                    "chunking_policy_version": "policy-v1",
                    "reranker_model": "reranker-v1",
                    "sparse_enabled": True,
                },
                "budget": {
                    "server_max_input_tokens": 12_000,
                    "reserved_answer_tokens": 1_200,
                },
                "candidates": [
                    {
                        "chunk_id": "chunk-2",
                        "source_path": "guide.md",
                        "start_offset": 20,
                        "end_offset": 30,
                        "post_rerank_rank": 2,
                        "excerpt": "second",
                        "included_in_context": False,
                    },
                    {
                        "chunk_id": "chunk-1",
                        "source_path": "guide.pdf",
                        "start_offset": 0,
                        "end_offset": 10,
                        "spans": [
                            {
                                "relative_locator": "guide.pdf",
                                "page_number": 2,
                                "row_number": None,
                                "start_offset": 0,
                                "end_offset": 10,
                                "offset_basis": "parsed_character",
                            }
                        ],
                        "post_rerank_rank": 1,
                        "excerpt": "first",
                        "included_in_context": True,
                    },
                ],
            },
            {
                "answer": "answer",
                "sources": [{"chunk_id": "chunk-1", "source_path": "guide.pdf"}],
            },
        )
    )

    class Response:
        def __init__(self, payload: dict[str, object]) -> None:
            self._body = BytesIO(json.dumps(payload).encode("utf-8"))

        def __enter__(self):
            return self

        def __exit__(self, *_: object) -> None:
            return None

        def read(self) -> bytes:
            return self._body.read()

    monkeypatch.setattr(
        runner_module,
        "urlopen",
        lambda *_args, **_kwargs: Response(next(responses)),
    )
    dataset = EvaluationDataset(
        "v1",
        "hash",
        (
            EvaluationCase(
                "case",
                "question",
                "direct",
                False,
                "answer",
                (EvidenceSpan("guide.pdf", page_numbers=(2,)),),
            ),
        ),
    )

    client = LocalApiEvaluationClient(base_url="http://127.0.0.1:8000")
    observation = client.run(dataset)[0]

    assert observation.retrieved == (
        EvidenceSpan("guide.pdf", 0, 10, page_numbers=(2,)),
        EvidenceSpan("guide.md", 20, 30),
    )
    assert observation.citations == (
        EvidenceSpan("guide.pdf", 0, 10, page_numbers=(2,)),
    )
    assert observation.retrieved_contexts == ("first",)
    assert client.configuration["reranker_model"] == "reranker-v1"
    assert client.configuration["evaluation_profile"] == "hybrid-mix-rerank"


def test_six_profiles_are_stable_and_legacy_mix_rejects_sparse_server(monkeypatch) -> None:
    assert EVALUATION_PROFILES == (
        "direct-dense",
        "direct-sparse",
        "direct-hybrid",
        "legacy-mix",
        "hybrid-mix",
        "hybrid-mix-rerank",
    )
    retrieval = {
        "status": "matched",
        "similarity_top_k": 5,
        "candidate_top_k": 20,
        "configuration": {
            "embedding_model": "BAAI/bge-m3",
            "chunking_policy_version": "policy-v2",
            "reranker_model": "reranker-v1",
            "sparse_enabled": True,
        },
        "budget": {
            "server_max_input_tokens": 12_000,
            "reserved_answer_tokens": 1_200,
        },
        "vector_recall": [],
        "candidates": [],
    }

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_: object) -> None:
            return None

        def read(self) -> bytes:
            return json.dumps(retrieval).encode("utf-8")

    monkeypatch.setattr(runner_module, "urlopen", lambda *_args, **_kwargs: Response())
    dataset = EvaluationDataset(
        "v1",
        "hash",
        (
            EvaluationCase(
                "case",
                "question",
                "mix",
                False,
                "answer",
                (EvidenceSpan("guide.md", 0, 10),),
            ),
        ),
    )

    with pytest.raises(EvaluationRunError, match="HYBRID_SPARSE_ENABLED=false"):
        LocalApiEvaluationClient(
            base_url="http://127.0.0.1:8000",
            profile="legacy-mix",
        ).run(dataset)


def test_direct_profile_requests_server_side_method_isolation(monkeypatch) -> None:
    payloads: list[dict[str, object]] = []
    responses = iter(
        (
            {
                "status": "matched",
                "similarity_top_k": 5,
                "candidate_top_k": 20,
                "configuration": {
                    "embedding_model": "BAAI/bge-m3",
                    "chunking_policy_version": "policy-v2",
                    "reranker_model": None,
                    "sparse_enabled": True,
                },
                "budget": {
                    "server_max_input_tokens": 12_000,
                    "reserved_answer_tokens": 1_200,
                },
                "candidates": [
                    {
                        "chunk_id": "dense-outside-hybrid-top-k",
                        "source_path": "guide.md",
                        "start_offset": 0,
                        "end_offset": 10,
                        "pre_rerank_rank": 1,
                        "excerpt": "dense-only evidence",
                        "included_in_context": True,
                    }
                ],
            },
            {"answer": "answer", "sources": []},
        )
    )

    class Response:
        def __init__(self, payload: dict[str, object]) -> None:
            self._body = BytesIO(json.dumps(payload).encode("utf-8"))

        def __enter__(self):
            return self

        def __exit__(self, *_: object) -> None:
            return None

        def read(self) -> bytes:
            return self._body.read()

    def urlopen(request, **_: object):
        payloads.append(json.loads(request.data.decode("utf-8")))
        return Response(next(responses))

    monkeypatch.setattr(runner_module, "urlopen", urlopen)
    dataset = EvaluationDataset(
        "v1",
        "hash",
        (
            EvaluationCase(
                "case",
                "question",
                "direct",
                False,
                "answer",
                (EvidenceSpan("guide.md", 0, 10),),
            ),
        ),
    )

    observation = LocalApiEvaluationClient(
        base_url="http://127.0.0.1:8000",
        profile="direct-dense",
    ).run(dataset)[0]

    assert payloads[0]["direct_method"] == "dense"
    assert observation.retrieved == (EvidenceSpan("guide.md", 0, 10),)
