"""Evaluation datasets keep stable source-span gold labels."""

import json
from pathlib import Path

import pytest

from backend.evaluation.dataset import EvaluationDataError, load_dataset


WORKSPACE = Path(__file__).resolve().parents[3]


def test_checked_in_dataset_is_ordered_versioned_and_source_validated() -> None:
    dataset = load_dataset(
        WORKSPACE / "evals/datasets/rag-v1.jsonl",
        workspace_root=WORKSPACE,
    )

    assert dataset.version == "rag-v1"
    assert len(dataset.cases) == 12
    assert [case.case_id for case in dataset.cases[:2]] == ["ranking-recall", "ranking-mrr"]
    assert sum(case.expected_no_result for case in dataset.cases) == 2
    assert dataset.cases[0].evidence[0].source_path == "retrieval-guide.md"
    assert dataset.cases[-2].evidence[0].page_numbers == (2,)
    assert dataset.cases[-1].evidence[0].row_numbers == (2,)


def test_dataset_rejects_invalid_source_interval(tmp_path: Path) -> None:
    dataset_path = tmp_path / "bad.jsonl"
    dataset_path.write_text(
        json.dumps(
            {
                "id": "bad",
                "question": "question",
                "retrieval_mode": "direct",
                "expected_no_result": False,
                "reference_answer": "answer",
                "evidence": [
                    {
                        "source_path": "retrieval-guide.md",
                        "start_offset": 0,
                        "end_offset": 100_000,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(EvaluationDataError, match="exceeds source"):
        load_dataset(dataset_path, workspace_root=WORKSPACE)


def test_page_and_row_evidence_overlap_without_chunk_ids() -> None:
    dataset = load_dataset(
        WORKSPACE / "evals/datasets/rag-v1.jsonl",
        workspace_root=WORKSPACE,
    )

    assert dataset.cases[-2].evidence[0].overlaps(
        dataset.cases[-2].evidence[0]
    )
    assert dataset.cases[-1].evidence[0].overlaps(
        dataset.cases[-1].evidence[0]
    )
    assert not dataset.cases[-2].evidence[0].overlaps(
        dataset.cases[-1].evidence[0]
    )
