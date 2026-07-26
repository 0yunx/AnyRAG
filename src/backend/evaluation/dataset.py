"""Strict JSONL evaluation dataset and observation loading."""

from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
from typing import Literal

RetrievalMode = Literal["direct", "entity", "relation", "mix"]


class EvaluationDataError(ValueError):
    """Raised when checked-in evaluation data is malformed or inconsistent."""


@dataclass(frozen=True)
class EvidenceSpan:
    source_path: str
    start_offset: int | None = None
    end_offset: int | None = None
    page_numbers: tuple[int, ...] = ()
    row_numbers: tuple[int, ...] = ()

    def overlaps(self, other: "EvidenceSpan") -> bool:
        if self.source_path != other.source_path:
            return False
        if self.page_numbers and other.page_numbers:
            return bool(set(self.page_numbers) & set(other.page_numbers))
        if self.row_numbers and other.row_numbers:
            return bool(set(self.row_numbers) & set(other.row_numbers))
        return (
            self.start_offset is not None
            and self.end_offset is not None
            and other.start_offset is not None
            and other.end_offset is not None
            and self.start_offset < other.end_offset
            and other.start_offset < self.end_offset
        )


@dataclass(frozen=True)
class EvaluationCase:
    case_id: str
    question: str
    retrieval_mode: RetrievalMode
    expected_no_result: bool
    reference_answer: str | None
    evidence: tuple[EvidenceSpan, ...]


@dataclass(frozen=True)
class EvaluationDataset:
    version: str
    content_hash: str
    cases: tuple[EvaluationCase, ...]

    def by_id(self) -> dict[str, EvaluationCase]:
        return {case.case_id: case for case in self.cases}


def _safe_source_path(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise EvaluationDataError("Evidence source_path must be non-empty.")
    normalized = PurePosixPath(value)
    if normalized.is_absolute() or ".." in normalized.parts:
        raise EvaluationDataError("Evidence source_path must be repository-relative.")
    return normalized.as_posix()


def parse_span(
    value: object, *, workspace_root: Path, corpus_root: Path | None = None
) -> EvidenceSpan:
    if not isinstance(value, dict):
        raise EvaluationDataError("Evidence entries must be objects.")
    source_path = _safe_source_path(value.get("source_path"))
    start = value.get("start_offset")
    end = value.get("end_offset")
    page_number = value.get("page_number")
    row_number = value.get("row_number")
    has_offsets = start is not None or end is not None
    if has_offsets and (
        not isinstance(start, int)
        or isinstance(start, bool)
        or not isinstance(end, int)
        or isinstance(end, bool)
        or not 0 <= start < end
    ):
        raise EvaluationDataError("Evidence offsets must form a non-empty interval.")
    if page_number is not None and (
        not isinstance(page_number, int) or isinstance(page_number, bool) or page_number < 1
    ):
        raise EvaluationDataError("Evidence page_number must be a positive integer.")
    if row_number is not None and (
        not isinstance(row_number, int) or isinstance(row_number, bool) or row_number < 1
    ):
        raise EvaluationDataError("Evidence row_number must be a positive integer.")
    if not has_offsets and page_number is None and row_number is None:
        raise EvaluationDataError("Evidence requires offsets, page_number, or row_number.")
    if page_number is not None and row_number is not None:
        raise EvaluationDataError("Evidence cannot select both a page and a row.")
    source_file = (corpus_root or workspace_root) / Path(*PurePosixPath(source_path).parts)
    if has_offsets:
        assert isinstance(start, int) and isinstance(end, int)
        try:
            text = source_file.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as error:
            raise EvaluationDataError(f"Evidence source is unavailable: {source_path}") from error
        if end > len(text):
            raise EvaluationDataError(f"Evidence interval exceeds source: {source_path}")
    elif not source_file.is_file():
        raise EvaluationDataError(f"Evidence source is unavailable: {source_path}")
    if page_number is not None and source_file.suffix.casefold() != ".pdf":
        raise EvaluationDataError("Page evidence requires a PDF source.")
    if row_number is not None and source_file.suffix.casefold() != ".csv":
        raise EvaluationDataError("Row evidence requires a CSV source.")
    return EvidenceSpan(
        source_path,
        start if has_offsets else None,
        end if has_offsets else None,
        (page_number,) if page_number is not None else (),
        (row_number,) if row_number is not None else (),
    )


def load_dataset(path: Path, *, workspace_root: Path) -> EvaluationDataset:
    try:
        raw = path.read_bytes()
    except OSError as error:
        raise EvaluationDataError("Evaluation dataset is unavailable.") from error
    cases: list[EvaluationCase] = []
    seen: set[str] = set()
    for line_number, raw_line in enumerate(raw.decode("utf-8").splitlines(), start=1):
        if not raw_line.strip():
            continue
        try:
            payload = json.loads(raw_line)
        except json.JSONDecodeError as error:
            raise EvaluationDataError(f"Invalid JSON on dataset line {line_number}.") from error
        if not isinstance(payload, dict):
            raise EvaluationDataError(f"Dataset line {line_number} must be an object.")
        case_id = payload.get("id")
        question = payload.get("question")
        mode = payload.get("retrieval_mode", "mix")
        expected_no_result = payload.get("expected_no_result")
        reference = payload.get("reference_answer")
        if not isinstance(case_id, str) or not case_id.strip() or case_id in seen:
            raise EvaluationDataError("Evaluation case IDs must be unique and non-empty.")
        if not isinstance(question, str) or not question.strip() or len(question) > 4_000:
            raise EvaluationDataError(f"Evaluation question is invalid: {case_id}")
        if mode not in {"direct", "entity", "relation", "mix"}:
            raise EvaluationDataError(f"Evaluation retrieval mode is invalid: {case_id}")
        if not isinstance(expected_no_result, bool):
            raise EvaluationDataError(f"expected_no_result must be boolean: {case_id}")
        evidence_value = payload.get("evidence")
        if not isinstance(evidence_value, list):
            raise EvaluationDataError(f"Evidence must be a list: {case_id}")
        evidence = tuple(
            parse_span(
                item,
                workspace_root=workspace_root,
                corpus_root=workspace_root / "evals" / "corpus",
            )
            for item in evidence_value
        )
        if expected_no_result:
            if evidence or reference is not None:
                raise EvaluationDataError(
                    f"No-result case must not contain evidence/reference: {case_id}"
                )
        elif not evidence or not isinstance(reference, str) or not reference.strip():
            raise EvaluationDataError(
                f"Answerable case requires evidence and reference answer: {case_id}"
            )
        for index, left in enumerate(evidence):
            if any(left.overlaps(right) for right in evidence[index + 1 :]):
                raise EvaluationDataError(f"Gold evidence spans overlap: {case_id}")
        seen.add(case_id)
        cases.append(
            EvaluationCase(
                case_id=case_id,
                question=question,
                retrieval_mode=mode,
                expected_no_result=expected_no_result,
                reference_answer=reference,
                evidence=evidence,
            )
        )
    if not cases:
        raise EvaluationDataError("Evaluation dataset must contain at least one case.")
    return EvaluationDataset(
        version=path.stem,
        content_hash=sha256(raw).hexdigest(),
        cases=tuple(cases),
    )
