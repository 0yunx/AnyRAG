"""The Agent must return a captured typed RAG result, never its own source claims."""

import asyncio
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
from typing import cast

import pytest
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import SystemMessage

from backend.agents.rag_agent import AgentChatWorkflow, AgentGroundingError, LangChainAgentRuntime, RagTool
from backend.core.contracts import QueryOptions, RagAnswer, RagSource
from backend.logging import InvocationContext, InvocationLogger
from backend.prompt import AGENT_RAG_PROMPT


@dataclass
class FakeAnswerWorkflow:
    result: RagAnswer
    calls: int = 0

    async def answer(
        self, *, question: str, options: QueryOptions, context: InvocationContext
    ) -> RagAnswer:
        self.calls += 1
        assert context.trace_id == "request-1"
        assert question == "Where is the guide?" and options.similarity_top_k == 2
        return self.result


class ToolCallingRuntime:
    async def run(
        self, *, question: str, rag_tool: RagTool, context: InvocationContext
    ) -> None:
        await rag_tool(question)


class ToolSkippingRuntime:
    async def run(
        self, *, question: str, rag_tool: RagTool, context: InvocationContext
    ) -> None:
        return None


class MemorySink:
    def __init__(self) -> None:
        self.records: list[dict[str, object]] = []

    def write(self, record: Mapping[str, object]) -> None:
        self.records.append(deepcopy(cast(dict[str, object], record)))


_CONTEXT = InvocationContext("request-1", "/agent/chat")


def _answer() -> RagAnswer:
    return RagAnswer("answered", "The guide is indexed.", [RagSource("doc", "chunk", "guide.md", 0.9, "guide")])


def test_agent_returns_the_tool_result_with_its_original_sources() -> None:
    answer_workflow = FakeAnswerWorkflow(_answer())
    workflow = AgentChatWorkflow(answer_rag=answer_workflow, runtime=ToolCallingRuntime())

    result = asyncio.run(
        workflow.answer(question="Where is the guide?", options=QueryOptions(2), context=_CONTEXT)
    )

    assert answer_workflow.calls == 1
    assert result is answer_workflow.result


def test_agent_fails_closed_when_it_does_not_call_the_required_tool() -> None:
    workflow = AgentChatWorkflow(answer_rag=FakeAnswerWorkflow(_answer()), runtime=ToolSkippingRuntime())

    with pytest.raises(AgentGroundingError):
        asyncio.run(
            workflow.answer(question="Where is the guide?", options=QueryOptions(2), context=_CONTEXT)
        )


class FakeAgent:
    async def ainvoke(self, _: object, config: object | None = None) -> None:
        assert isinstance(config, dict) and config["callbacks"]
        return None


def test_langchain_runtime_uses_the_project_prompt_template(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    def fake_create_agent(_: BaseChatModel, **kwargs: object) -> FakeAgent:
        captured.update(kwargs)
        return FakeAgent()

    monkeypatch.setattr("backend.agents.rag_agent.create_agent", fake_create_agent)
    runtime = LangChainAgentRuntime(
        cast(BaseChatModel, object()),
        invocation_logger=InvocationLogger(MemorySink()),
        provider="openai_compatible",
        model_name="test-model",
    )

    asyncio.run(
        runtime.run(
            question="Where is the guide?",
            rag_tool=lambda _: _tool_result(),
            context=_CONTEXT,
        )
    )

    message = cast(SystemMessage, captured["system_prompt"])
    assert message.content == AGENT_RAG_PROMPT.format_messages()[0].content
    assert "must call answer_with_rag" in cast(str, message.content)


async def _tool_result() -> dict[str, object]:
    return {"status": "no_match"}
