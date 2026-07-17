import json
from pathlib import Path

from backend.logging.trace_reader import TraceReader


def test_trace_reader_projects_question_sources_stages_and_safe_error(tmp_path: Path) -> None:
    directory = tmp_path / "llamaindex" / "2026-07-17"
    directory.mkdir(parents=True)
    record = {
        "schema_version": "1", "trace_id": "request-1", "component": "llamaindex",
        "route": "/api/rag/ask", "outcome": "failed", "started_at": "2026-07-17T10:00:00Z",
        "duration_ms": 42, "model": "local-model", "message": {"question": "What?", "stages": []},
        "result": None, "error": {"code": "rag_synthesis_failed", "type": "PrivateError"},
    }
    (directory / "invocation.json").write_text(json.dumps(record), encoding="utf-8")
    (directory / "broken.json").write_text("not json", encoding="utf-8")

    reader = TraceReader(tmp_path)

    assert reader.list()[0].error_category == "Answer generation"
    detail = reader.detail("request-1")
    assert detail is not None
    assert detail["question"] == "What?"
    assert detail["error_category"] == "Answer generation"
    assert "PrivateError" not in str(detail)
