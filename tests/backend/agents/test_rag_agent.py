"""The Agent must return a captured typed RAG result, never its own source claims."""

import asyncio
from dataclasses import dataclass

import pytest

from backend.agents.rag_agent import AgentChatWorkflow, AgentGroundingError, RagTool
from backend.core.contracts import QueryOptions, RagAnswer, RagSource


@dataclass
class FakeAnswerWorkflow:
    result: RagAnswer
    calls: int = 0

    async def answer(self, *, question: str, options: QueryOptions) -> RagAnswer:
        self.calls += 1
        assert question == "Where is the guide?" and options.similarity_top_k == 2
        return self.result


class ToolCallingRuntime:
    async def run(self, *, question: str, rag_tool: RagTool) -> None:
        await rag_tool(question)


class ToolSkippingRuntime:
    async def run(self, *, question: str, rag_tool: RagTool) -> None:
        return None


def _answer() -> RagAnswer:
    return RagAnswer("answered", "The guide is indexed.", [RagSource("doc", "chunk", "guide.md", 0.9, "guide")])


def test_agent_returns_the_tool_result_with_its_original_sources() -> None:
    answer_workflow = FakeAnswerWorkflow(_answer())
    workflow = AgentChatWorkflow(answer_rag=answer_workflow, runtime=ToolCallingRuntime())

    result = asyncio.run(workflow.answer(question="Where is the guide?", options=QueryOptions(2)))

    assert answer_workflow.calls == 1
    assert result is answer_workflow.result


def test_agent_fails_closed_when_it_does_not_call_the_required_tool() -> None:
    workflow = AgentChatWorkflow(answer_rag=FakeAnswerWorkflow(_answer()), runtime=ToolSkippingRuntime())

    with pytest.raises(AgentGroundingError):
        asyncio.run(workflow.answer(question="Where is the guide?", options=QueryOptions(2)))
