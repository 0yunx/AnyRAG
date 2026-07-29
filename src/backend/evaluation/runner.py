"""Offline-fixture and local-HTTP evaluation execution."""

import csv
import json
from pathlib import Path
from typing import Any, Literal
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from backend.evaluation.dataset import (
    EvaluationDataError,
    EvaluationDataset,
    EvidenceSpan,
    parse_span,
)
from backend.evaluation.metrics import CaseObservation


class EvaluationRunError(RuntimeError):
    """Raised when an evaluation target cannot return a valid safe response."""


EvaluationProfile = Literal[
    "direct-dense",
    "direct-sparse",
    "direct-hybrid",
    "legacy-mix",
    "hybrid-mix",
    "hybrid-mix-rerank",
]
EVALUATION_PROFILES: tuple[EvaluationProfile, ...] = (
    "direct-dense",
    "direct-sparse",
    "direct-hybrid",
    "legacy-mix",
    "hybrid-mix",
    "hybrid-mix-rerank",
)


def load_fixture_observations(
    path: Path,
    *,
    dataset: EvaluationDataset,
    workspace_root: Path,
) -> tuple[CaseObservation, ...]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError) as error:
        raise EvaluationDataError("Fixture observations are unavailable.") from error
    observations: list[CaseObservation] = []
    for line_number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError as error:
            raise EvaluationDataError(
                f"Invalid JSON on fixture line {line_number}."
            ) from error
        if not isinstance(payload, dict):
            raise EvaluationDataError("Fixture observation must be an object.")
        case_id = payload.get("case_id")
        retrieved = payload.get("retrieved")
        citations = payload.get("citations")
        no_result = payload.get("no_result")
        response = payload.get("response", "")
        if not isinstance(case_id, str) or not isinstance(retrieved, list):
            raise EvaluationDataError("Fixture observation identity/retrieval is invalid.")
        if not isinstance(citations, list) or not isinstance(no_result, bool):
            raise EvaluationDataError("Fixture citation/no-result fields are invalid.")
        if not isinstance(response, str):
            raise EvaluationDataError("Fixture response must be a string.")
        observations.append(
            CaseObservation(
                case_id=case_id,
                retrieved=tuple(
                    parse_span(
                        item,
                        workspace_root=workspace_root,
                        corpus_root=workspace_root / "evals" / "corpus",
                    )
                    for item in retrieved
                ),
                citations=tuple(
                    parse_span(
                        item,
                        workspace_root=workspace_root,
                        corpus_root=workspace_root / "evals" / "corpus",
                    )
                    for item in citations
                ),
                no_result=no_result,
                response=response,
                retrieved_contexts=tuple(
                    _span_text(
                        parse_span(
                            item,
                            workspace_root=workspace_root,
                            corpus_root=workspace_root / "evals" / "corpus",
                        ),
                        workspace_root / "evals" / "corpus",
                    )
                    for item in retrieved
                ),
            )
        )
    expected_ids = {case.case_id for case in dataset.cases}
    observed_ids = [item.case_id for item in observations]
    if set(observed_ids) != expected_ids or len(observed_ids) != len(set(observed_ids)):
        raise EvaluationDataError("Fixture observations must match the dataset exactly once.")
    return tuple(observations)


def _span_text(span: EvidenceSpan, corpus_root: Path) -> str:
    path = corpus_root / Path(span.source_path)
    if span.start_offset is not None and span.end_offset is not None:
        text = path.read_text(encoding="utf-8")
        return text[span.start_offset : span.end_offset]
    if span.page_numbers:
        import pymupdf

        with pymupdf.open(path) as document:
            return "\n".join(
                document.load_page(page_number - 1).get_text()
                for page_number in span.page_numbers
            ).strip()
    rows: list[str] = []
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream)
        previous_line = 0
        for row in reader:
            row_number = previous_line + 1
            previous_line = reader.line_num
            if row_number in span.row_numbers:
                rows.append(", ".join(row))
    return "\n".join(rows)


def _candidate_span(item: dict[str, Any]) -> EvidenceSpan:
    try:
        source_path = str(item["source_path"])
        start_offset = int(item["start_offset"])
        end_offset = int(item["end_offset"])
    except (KeyError, TypeError, ValueError) as error:
        raise EvaluationRunError("Retrieval response has invalid candidates.") from error
    raw_spans = item.get("spans", [])
    if not isinstance(raw_spans, list):
        raise EvaluationRunError("Retrieval response has invalid candidate spans.")
    pages: list[int] = []
    rows: list[int] = []
    for raw_span in raw_spans:
        if not isinstance(raw_span, dict):
            raise EvaluationRunError("Retrieval response has invalid candidate spans.")
        page_number = raw_span.get("page_number")
        row_number = raw_span.get("row_number")
        if isinstance(page_number, int) and not isinstance(page_number, bool):
            pages.append(page_number)
        if isinstance(row_number, int) and not isinstance(row_number, bool):
            rows.append(row_number)
    return EvidenceSpan(
        source_path,
        start_offset,
        end_offset,
        tuple(dict.fromkeys(pages)),
        tuple(dict.fromkeys(rows)),
    )


class LocalApiEvaluationClient:
    def __init__(
        self,
        *,
        base_url: str,
        profile: EvaluationProfile = "hybrid-mix-rerank",
        timeout_seconds: float = 30.0,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._profile = profile
        self._timeout = timeout_seconds
        self.configuration: dict[str, object] = {}

    def run(self, dataset: EvaluationDataset) -> tuple[CaseObservation, ...]:
        return tuple(self._case(case) for case in dataset.cases)

    def _case(self, case: Any) -> CaseObservation:
        request_payload = {
            "question": case.question,
            "similarity_top_k": 5,
            "retrieval_mode": (
                "direct" if self._profile.startswith("direct-") else "mix"
            ),
        }
        if self._profile.startswith("direct-"):
            request_payload["direct_method"] = self._profile.removeprefix("direct-")
        retrieval = self._post("/api/rag/retrieve", request_payload)
        if not self.configuration:
            configuration = retrieval.get("configuration")
            budget = retrieval.get("budget")
            if not isinstance(configuration, dict) or not isinstance(budget, dict):
                raise EvaluationRunError("Retrieval response has no configuration identity.")
            self.configuration = {
                **configuration,
                "evaluation_profile": self._profile,
                "similarity_top_k": retrieval.get("similarity_top_k"),
                "candidate_top_k": retrieval.get("candidate_top_k"),
                "server_max_input_tokens": budget.get("server_max_input_tokens"),
                "reserved_answer_tokens": budget.get("reserved_answer_tokens"),
            }
            sparse_enabled = configuration.get("sparse_enabled")
            if self._profile == "legacy-mix" and sparse_enabled is not False:
                raise EvaluationRunError(
                    "legacy-mix evaluation requires HYBRID_SPARSE_ENABLED=false."
                )
            if self._profile in {
                "direct-sparse",
                "direct-hybrid",
                "hybrid-mix",
                "hybrid-mix-rerank",
            } and sparse_enabled is not True:
                raise EvaluationRunError(
                    "The selected evaluation profile requires learned sparse retrieval."
                )
        answer = self._post("/api/rag/ask", request_payload)
        candidates = [
            item
            for item in retrieval.get("candidates", [])
            if isinstance(item, dict)
        ]
        candidates = self._ordered_candidates(retrieval, candidates)
        spans_by_chunk: dict[str, EvidenceSpan] = {}
        retrieved: list[EvidenceSpan] = []
        contexts: list[str] = []
        for item in candidates:
            try:
                span = _candidate_span(item)
                chunk_id = str(item["chunk_id"])
                excerpt = str(item.get("excerpt", ""))
            except (KeyError, TypeError, ValueError) as error:
                raise EvaluationRunError("Retrieval response has invalid candidates.") from error
            retrieved.append(span)
            if item.get("included_in_context") is True:
                contexts.append(excerpt)
            spans_by_chunk[chunk_id] = span
        citations = tuple(
            spans_by_chunk.get(
                str(source.get("chunk_id", "")),
                EvidenceSpan(str(source.get("source_path", "")), 0, 0),
            )
            for source in answer.get("sources", [])
            if isinstance(source, dict)
        )
        return CaseObservation(
            case_id=case.case_id,
            retrieved=tuple(retrieved),
            citations=citations,
            no_result=not retrieved,
            response=str(answer.get("answer", "")),
            retrieved_contexts=tuple(contexts),
        )

    def _ordered_candidates(
        self,
        retrieval: dict[str, Any],
        candidates: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        if self._profile == "direct-hybrid":
            candidates = [
                item
                for item in candidates
                if "direct" in item.get("retrieval_paths", [])
            ]
        rank_field = (
            "post_rerank_rank"
            if self._profile == "hybrid-mix-rerank"
            else "pre_rerank_rank"
        )
        ranked = [item for item in candidates if item.get(rank_field) is not None]
        ranked.sort(key=lambda item: int(item[rank_field]))
        return ranked

    def _post(self, path: str, payload: dict[str, object]) -> dict[str, Any]:
        request = Request(
            self._base_url + path,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urlopen(request, timeout=self._timeout) as response:  # noqa: S310
                value = json.loads(response.read().decode("utf-8"))
        except (HTTPError, URLError, TimeoutError, OSError, json.JSONDecodeError) as error:
            raise EvaluationRunError(f"Local evaluation API failed for {path}.") from error
        if not isinstance(value, dict):
            raise EvaluationRunError("Local evaluation API returned an invalid object.")
        return value
