"""Framework-neutral invocation record lifecycle and local JSON sink."""

import json
import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic
from typing import Protocol
from uuid import uuid4

_logger = logging.getLogger(__name__)
_SAFE_PATH_PART = re.compile(r"^[A-Za-z0-9_-]+$")


@dataclass(frozen=True)
class InvocationContext:
    """Request correlation values passed explicitly across orchestration layers."""

    trace_id: str
    route: str | None


class InvocationLogSink(Protocol):
    """Persistence boundary used by production JSON files and in-memory tests."""

    def write(self, record: Mapping[str, object]) -> None: ...


class JsonInvocationLogSink:
    """Write one atomically replaced JSON document per invocation."""

    def __init__(self, root: Path) -> None:
        self._root = root

    def write(self, record: Mapping[str, object]) -> None:
        component = record.get("component")
        invocation_id = record.get("invocation_id")
        started_at = record.get("started_at")
        try:
            if not isinstance(component, str) or not _SAFE_PATH_PART.fullmatch(component):
                raise ValueError("Unsafe invocation component.")
            if not isinstance(invocation_id, str) or not _SAFE_PATH_PART.fullmatch(invocation_id):
                raise ValueError("Unsafe invocation identifier.")
            if not isinstance(started_at, str) or len(started_at) < 10:
                raise ValueError("Invalid invocation start time.")
            directory = self._root / component / started_at[:10]
            directory.mkdir(parents=True, exist_ok=True)
            target = directory / f"{invocation_id}.json"
            temporary = directory / f"{invocation_id}.json.tmp"
            temporary.write_text(
                json.dumps(record, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            temporary.replace(target)
        except (OSError, TypeError, ValueError) as error:
            _logger.error(
                "invocation_log_write_failed component=%s invocation_id=%s cause=%s",
                component,
                invocation_id,
                type(error).__name__,
            )


class InvocationLogger:
    """Create independent invocation runs backed by one injected sink."""

    def __init__(self, sink: InvocationLogSink) -> None:
        self._sink = sink

    def start(
        self,
        *,
        context: InvocationContext,
        component: str,
        operation: str,
        provider: str,
        model: str,
        invocation_id: str | None = None,
        parent_invocation_id: str | None = None,
    ) -> "InvocationRun":
        return InvocationRun(
            sink=self._sink,
            context=context,
            component=component,
            operation=operation,
            provider=provider,
            model=model,
            invocation_id=invocation_id or str(uuid4()),
            parent_invocation_id=parent_invocation_id,
        )


class InvocationRun:
    """Own one started-to-final invocation record."""

    def __init__(
        self,
        *,
        sink: InvocationLogSink,
        context: InvocationContext,
        component: str,
        operation: str,
        provider: str,
        model: str,
        invocation_id: str,
        parent_invocation_id: str | None,
    ) -> None:
        started = datetime.now(UTC)
        self._sink = sink
        self._started_monotonic = monotonic()
        self._record: dict[str, object] = {
            "schema_version": "1",
            "event": "model_invocation" if component == "langchain" else "rag_invocation",
            "invocation_id": invocation_id,
            "trace_id": context.trace_id,
            "parent_invocation_id": parent_invocation_id,
            "component": component,
            "operation": operation,
            "stage": "started",
            "provider": provider,
            "model": model,
            "route": context.route,
            "started_at": _timestamp(started),
            "finished_at": None,
            "duration_ms": None,
            "outcome": "started",
            "stream": {"enabled": False, "completed": True, "chunk_count": None},
            "message": None,
            "result": None,
            "tokens": _unavailable_tokens(),
            "error": None,
        }
        self._sink.write(self._record)

    def succeed(
        self,
        *,
        stage: str,
        message: Mapping[str, object] | None = None,
        result: Mapping[str, object] | None = None,
        tokens: Mapping[str, object] | None = None,
        stream_enabled: bool = False,
        stream_completed: bool = True,
        chunk_count: int | None = None,
    ) -> None:
        self._finish(
            outcome="succeeded",
            stage=stage,
            message=message,
            result=result,
            tokens=tokens,
            stream_enabled=stream_enabled,
            stream_completed=stream_completed,
            chunk_count=chunk_count,
            error=None,
        )

    def fail(
        self,
        *,
        stage: str,
        code: str,
        error_type: str,
        retryable: bool,
        message: Mapping[str, object] | None = None,
        stream_enabled: bool = False,
        stream_completed: bool = True,
        chunk_count: int | None = None,
    ) -> None:
        self._finish(
            outcome="failed",
            stage=stage,
            message=message,
            result=None,
            tokens=_tokens_from_message(message),
            stream_enabled=stream_enabled,
            stream_completed=stream_completed,
            chunk_count=chunk_count,
            error={"code": code, "type": error_type, "retryable": retryable},
        )

    def _finish(
        self,
        *,
        outcome: str,
        stage: str,
        message: Mapping[str, object] | None,
        result: Mapping[str, object] | None,
        tokens: Mapping[str, object] | None,
        stream_enabled: bool,
        stream_completed: bool,
        chunk_count: int | None,
        error: Mapping[str, object] | None,
    ) -> None:
        self._record.update(
            {
                "stage": stage,
                "finished_at": _timestamp(datetime.now(UTC)),
                "duration_ms": max(0, round((monotonic() - self._started_monotonic) * 1000)),
                "outcome": outcome,
                "stream": {
                    "enabled": stream_enabled,
                    "completed": stream_completed,
                    "chunk_count": chunk_count,
                },
                "message": dict(message) if message is not None else None,
                "result": dict(result) if result is not None else None,
                "tokens": dict(tokens) if tokens is not None else _unavailable_tokens(),
                "error": dict(error) if error is not None else None,
            }
        )
        self._sink.write(self._record)


def normalized_tokens(message: Mapping[str, object] | None) -> dict[str, object]:
    """Map LangChain usage metadata to the cross-component token summary."""
    return _tokens_from_message(message)


def _tokens_from_message(message: Mapping[str, object] | None) -> dict[str, object]:
    if message is None:
        return _unavailable_tokens()
    usage = message.get("usage_metadata")
    if not isinstance(usage, Mapping):
        return _unavailable_tokens()
    values = {
        "input": usage.get("input_tokens"),
        "output": usage.get("output_tokens"),
        "total": usage.get("total_tokens"),
    }
    if not any(isinstance(value, int) and value >= 0 for value in values.values()):
        return _unavailable_tokens()
    return {"availability": "reported", **values}


def _unavailable_tokens() -> dict[str, object]:
    return {"availability": "unavailable", "input": None, "output": None, "total": None}


def _timestamp(value: datetime) -> str:
    return value.isoformat(timespec="milliseconds").replace("+00:00", "Z")
