"""LangChain callback adapter for local invocation records."""

from dataclasses import dataclass
from typing import Any, cast
from uuid import UUID

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import AIMessageChunk, BaseMessage
from langchain_core.outputs import ChatGenerationChunk, GenerationChunk, LLMResult

from backend.logging import InvocationContext, InvocationLogger, InvocationRun
from backend.logging.invocation import normalized_tokens

_MESSAGE_FIELDS = (
    "content",
    "id",
    "type",
    "name",
    "example",
    "additional_kwargs",
    "response_metadata",
    "tool_calls",
    "invalid_tool_calls",
    "usage_metadata",
)


@dataclass
class _RunState:
    invocation: InvocationRun
    aggregate: AIMessageChunk | None = None
    chunk_count: int = 0


class LangChainInvocationCallback(BaseCallbackHandler):
    """Record every Agent chat-model run without retaining stream chunks."""

    run_inline = True

    def __init__(
        self,
        *,
        invocation_logger: InvocationLogger,
        context: InvocationContext,
        provider: str,
        model: str,
    ) -> None:
        self._invocation_logger = invocation_logger
        self._context = context
        self._provider = provider
        self._model = model
        self._runs: dict[UUID, _RunState] = {}

    def on_chat_model_start(
        self,
        serialized: dict[str, Any],
        messages: list[list[BaseMessage]],
        *,
        run_id: UUID,
        parent_run_id: UUID | None = None,
        **kwargs: Any,
    ) -> None:
        del serialized, messages, kwargs
        self._runs[run_id] = _RunState(
            self._invocation_logger.start(
                context=self._context,
                component="langchain",
                operation="agent_model",
                provider=self._provider,
                model=self._model,
                invocation_id=str(run_id),
                parent_invocation_id=str(parent_run_id) if parent_run_id else None,
            )
        )

    def on_llm_new_token(
        self,
        token: str | list[str | dict[str, Any]],
        *,
        chunk: GenerationChunk | ChatGenerationChunk | None = None,
        run_id: UUID,
        parent_run_id: UUID | None = None,
        tags: list[str] | None = None,
        **kwargs: Any,
    ) -> None:
        del token, parent_run_id, tags, kwargs
        state = self._runs.get(run_id)
        if state is None or not isinstance(chunk, ChatGenerationChunk):
            return
        if not isinstance(chunk.message, AIMessageChunk):
            return
        state.chunk_count += 1
        if state.aggregate is None:
            state.aggregate = chunk.message
        else:
            state.aggregate = cast(AIMessageChunk, state.aggregate + chunk.message)

    def on_llm_end(self, response: LLMResult, *, run_id: UUID, **kwargs: Any) -> None:
        del kwargs
        state = self._runs.pop(run_id, None)
        if state is None:
            return
        message = state.aggregate or _first_message(response)
        if message is None:
            state.invocation.fail(
                stage="agent_model_response",
                code="agent_response_invalid",
                error_type="MissingAIMessage",
                retryable=False,
                stream_enabled=state.chunk_count > 0,
                stream_completed=True,
                chunk_count=state.chunk_count or None,
            )
            return
        serialized = _serialize_message(message)
        state.invocation.succeed(
            stage="agent_model_response",
            message=serialized,
            tokens=normalized_tokens(serialized),
            stream_enabled=state.chunk_count > 0,
            stream_completed=True,
            chunk_count=state.chunk_count or None,
        )

    def on_llm_error(
        self,
        error: BaseException,
        *,
        run_id: UUID,
        **kwargs: Any,
    ) -> None:
        del kwargs
        state = self._runs.pop(run_id, None)
        if state is None:
            return
        message = _serialize_message(state.aggregate) if state.aggregate is not None else None
        state.invocation.fail(
            stage="agent_model_request",
            code="model_provider_unavailable",
            error_type=type(error).__name__,
            retryable=True,
            message=message,
            stream_enabled=state.chunk_count > 0,
            stream_completed=False if state.chunk_count else True,
            chunk_count=state.chunk_count or None,
        )


def _first_message(response: LLMResult) -> BaseMessage | None:
    for generation_list in response.generations:
        for generation in generation_list:
            message = getattr(generation, "message", None)
            if isinstance(message, BaseMessage):
                return message
    return None


def _serialize_message(message: BaseMessage) -> dict[str, object]:
    dumped = message.model_dump(mode="json")
    defaults: dict[str, object] = {
        "content": "",
        "id": None,
        "type": "ai",
        "name": None,
        "example": False,
        "additional_kwargs": {},
        "response_metadata": {},
        "tool_calls": [],
        "invalid_tool_calls": [],
        "usage_metadata": None,
    }
    result = {field: dumped.get(field, defaults[field]) for field in _MESSAGE_FIELDS}
    result["type"] = "ai"
    return result
