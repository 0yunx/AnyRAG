"""Invocation records use one local JSON file and never affect business control flow."""

import json
from pathlib import Path

from _pytest.logging import LogCaptureFixture

from backend.logging import InvocationContext, InvocationLogger, JsonInvocationLogSink


def test_json_sink_replaces_started_record_with_utf8_result(tmp_path: Path) -> None:
    logger = InvocationLogger(JsonInvocationLogSink(tmp_path))
    invocation = logger.start(
        context=InvocationContext("request-1", "/rag/ask"),
        component="llamaindex",
        operation="rag_query",
        provider="openai_compatible",
        model="test-model",
        invocation_id="invocation-1",
    )

    invocation.succeed(
        stage="completed",
        result={"status": "answered", "content": "完整回答", "sources": []},
    )

    files = list(tmp_path.glob("llamaindex/*/invocation-1.json"))
    assert len(files) == 1
    record = json.loads(files[0].read_text(encoding="utf-8"))
    assert record["outcome"] == "succeeded"
    assert record["result"]["content"] == "完整回答"
    assert record["trace_id"] == "request-1"
    assert record["duration_ms"] >= 0


def test_json_sink_failure_is_non_fatal_and_secret_safe(
    tmp_path: Path, caplog: LogCaptureFixture
) -> None:
    blocked_root = tmp_path / "not-a-directory"
    blocked_root.write_text("occupied", encoding="utf-8")
    logger = InvocationLogger(JsonInvocationLogSink(blocked_root))

    logger.start(
        context=InvocationContext("request-1", "/agent/chat"),
        component="langchain",
        operation="agent_model",
        provider="openai_compatible",
        model="test-model",
        invocation_id="invocation-2",
    )

    assert "invocation_log_write_failed" in caplog.text
