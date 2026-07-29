"""Validate local invocation JSON and project it to the debug-console contract."""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class TraceSummary:
    trace_id: str
    route: str | None
    outcome: str
    started_at: str
    duration_ms: int | None
    model: str
    error_category: str | None


_ERROR_NAMES = {
    "reranker_network_unavailable": "Reranker network",
    "reranker_service_unavailable": "Reranker service",
    "rag_retrieval_failed": "Retrieval",
    "rag_synthesis_failed": "Answer generation",
    "rag_source_mapping_failed": "Citation mapping",
    "rag_response_invalid": "Answer format",
    "rag_response_empty": "Empty answer",
}


class TraceReader:
    def __init__(self, root: Path) -> None:
        self._root = root

    def _records(self) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        if not self._root.exists():
            return records
        for path in self._root.glob("*/*/*.json"):
            try:
                value = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(value, dict) and value.get("schema_version") == "1":
                    records.append(value)
            except (OSError, UnicodeError, json.JSONDecodeError):
                continue
        return records

    @staticmethod
    def _safe_error(record: dict[str, Any]) -> str | None:
        error = record.get("error")
        code = error.get("code") if isinstance(error, dict) else None
        return _ERROR_NAMES.get(code, "Request failed") if isinstance(code, str) else None

    def list(self) -> list[TraceSummary]:
        grouped: dict[str, list[dict[str, Any]]] = {}
        for record in self._records():
            trace_id = record.get("trace_id")
            started_at = record.get("started_at")
            if not isinstance(trace_id, str) or not isinstance(started_at, str):
                continue
            grouped.setdefault(trace_id, []).append(record)
        by_trace = {
            trace_id: next(
                (record for record in records if record.get("component") == "llamaindex"),
                min(records, key=lambda record: str(record.get("started_at", ""))),
            )
            for trace_id, records in grouped.items()
        }
        summaries = [
            TraceSummary(
                trace_id=trace_id,
                route=record.get("route") if isinstance(record.get("route"), str) else None,
                outcome=str(record.get("outcome", "unknown")),
                started_at=str(record["started_at"]),
                duration_ms=record.get("duration_ms") if isinstance(record.get("duration_ms"), int) else None,
                model=str(record.get("model", "unknown")),
                error_category=self._safe_error(record),
            )
            for trace_id, record in by_trace.items()
        ]
        return sorted(summaries, key=lambda item: item.started_at, reverse=True)

    def detail(self, trace_id: str) -> dict[str, object] | None:
        records = [record for record in self._records() if record.get("trace_id") == trace_id]
        if not records:
            return None
        rag = next((record for record in records if record.get("component") == "llamaindex"), records[0])
        raw_message = rag.get("message")
        raw_result = rag.get("result")
        message: dict[str, Any] = raw_message if isinstance(raw_message, dict) else {}
        result: dict[str, Any] = raw_result if isinstance(raw_result, dict) else {}
        return {
            "trace_id": trace_id,
            "route": rag.get("route"),
            "outcome": rag.get("outcome"),
            "started_at": rag.get("started_at"),
            "duration_ms": rag.get("duration_ms"),
            "model": rag.get("model"),
            "question": message.get("question"),
            "answer": result.get("content"),
            "sources": result.get("sources", []),
            "stages": result.get("stages", message.get("stages", [])),
            "error_category": self._safe_error(rag),
        }
