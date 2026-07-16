"""LangChain callback records complete messages and aggregates streams in memory."""

from collections.abc import Mapping
from copy import deepcopy
from typing import cast
from uuid import uuid4

from langchain_core.messages import AIMessage, AIMessageChunk
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, LLMResult

from backend.agents.invocation_callback import LangChainInvocationCallback
from backend.logging import InvocationContext, InvocationLogger


class MemorySink:
    def __init__(self) -> None:
        self.records: list[dict[str, object]] = []

    def write(self, record: Mapping[str, object]) -> None:
        self.records.append(deepcopy(cast(dict[str, object], record)))


def _callback(sink: MemorySink) -> LangChainInvocationCallback:
    return LangChainInvocationCallback(
        invocation_logger=InvocationLogger(sink),
        context=InvocationContext("request-1", "/agent/chat"),
        provider="openai_compatible",
        model="test-model",
    )


def test_invoke_result_keeps_complete_ai_message_and_tool_arguments() -> None:
    sink = MemorySink()
    callback = _callback(sink)
    run_id = uuid4()
    callback.on_chat_model_start({}, [[]], run_id=run_id)
    message = AIMessage(
        content="完整回答",
        id=f"run-{run_id}-0",
        additional_kwargs={
            "tool_calls": [
                {
                    "id": "call-1",
                    "type": "function",
                    "function": {"name": "get_weather", "arguments": '{"location":"Beijing"}'},
                }
            ],
            "refusal": None,
        },
        response_metadata={"finish_reason": "stop", "model_name": "test-model"},
        tool_calls=[
            {
                "name": "get_weather",
                "args": {"location": "Beijing"},
                "id": "call-1",
                "type": "tool_call",
            }
        ],
        usage_metadata={"input_tokens": 12, "output_tokens": 15, "total_tokens": 27},
    )

    callback.on_llm_end(
        LLMResult(generations=[[ChatGeneration(message=message)]]), run_id=run_id
    )

    final = sink.records[-1]
    logged_message = cast(dict[str, object], final["message"])
    assert logged_message["content"] == "完整回答"
    assert logged_message["type"] == "ai"
    assert logged_message["additional_kwargs"] == message.additional_kwargs
    assert logged_message["tool_calls"] == message.tool_calls
    assert final["tokens"] == {
        "availability": "reported",
        "input": 12,
        "output": 15,
        "total": 27,
    }


def test_stream_keeps_only_aggregate_and_marks_partial_failure() -> None:
    sink = MemorySink()
    callback = _callback(sink)
    run_id = uuid4()
    callback.on_chat_model_start({}, [[]], run_id=run_id)
    callback.on_llm_new_token(
        "第一段",
        chunk=ChatGenerationChunk(message=AIMessageChunk(content="第一段")),
        run_id=run_id,
    )
    callback.on_llm_new_token(
        "第二段",
        chunk=ChatGenerationChunk(message=AIMessageChunk(content="第二段")),
        run_id=run_id,
    )

    callback.on_llm_error(RuntimeError("private provider body"), run_id=run_id)

    final = sink.records[-1]
    logged_message = cast(dict[str, object], final["message"])
    assert logged_message["content"] == "第一段第二段"
    assert final["stream"] == {"enabled": True, "completed": False, "chunk_count": 2}
    assert "chunks" not in final
    assert "private provider body" not in str(final)


def test_stream_aggregates_tool_arguments_finish_reason_and_usage() -> None:
    sink = MemorySink()
    callback = _callback(sink)
    run_id = uuid4()
    callback.on_chat_model_start({}, [[]], run_id=run_id)
    callback.on_llm_new_token(
        "天气",
        chunk=ChatGenerationChunk(message=AIMessageChunk(content="天气")),
        run_id=run_id,
    )
    callback.on_llm_new_token(
        "",
        chunk=ChatGenerationChunk(
            message=AIMessageChunk(
                content="",
                tool_call_chunks=[
                    {
                        "name": "get_weather",
                        "args": '{"loc',
                        "id": "call-1",
                        "index": 0,
                        "type": "tool_call_chunk",
                    }
                ],
            )
        ),
        run_id=run_id,
    )
    callback.on_llm_new_token(
        "",
        chunk=ChatGenerationChunk(
            message=AIMessageChunk(
                content="",
                tool_call_chunks=[
                    {
                        "name": None,
                        "args": 'ation":"Beijing"}',
                        "id": None,
                        "index": 0,
                        "type": "tool_call_chunk",
                    }
                ],
            )
        ),
        run_id=run_id,
    )
    callback.on_llm_new_token(
        "",
        chunk=ChatGenerationChunk(
            message=AIMessageChunk(
                content="",
                response_metadata={"finish_reason": "tool_calls"},
                usage_metadata={"input_tokens": 12, "output_tokens": 15, "total_tokens": 27},
            )
        ),
        run_id=run_id,
    )

    callback.on_llm_end(
        LLMResult(generations=[[ChatGeneration(message=AIMessage(content="ignored"))]]),
        run_id=run_id,
    )

    final = sink.records[-1]
    message = cast(dict[str, object], final["message"])
    tool_calls = cast(list[dict[str, object]], message["tool_calls"])
    assert message["content"] == "天气"
    assert tool_calls[0]["args"] == {"location": "Beijing"}
    assert cast(dict[str, object], message["response_metadata"])["finish_reason"] == "tool_calls"
    assert final["tokens"] == {
        "availability": "reported",
        "input": 12,
        "output": 15,
        "total": 27,
    }
    assert final["stream"] == {"enabled": True, "completed": True, "chunk_count": 4}
