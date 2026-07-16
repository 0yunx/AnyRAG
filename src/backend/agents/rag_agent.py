"""Stateless LangChain Agent restricted to the typed project RAG tool."""

from collections.abc import Awaitable, Callable
from typing import Protocol

from langchain.agents import create_agent
from langchain_core.language_models import BaseChatModel
from langchain_core.tools import tool

from backend.agents.invocation_callback import LangChainInvocationCallback
from backend.core.contracts import QueryOptions, RagAnswer
from backend.logging import InvocationContext, InvocationLogger
from backend.prompt import render_agent_system_prompt
from backend.workflows.rag_answer import AnswerRagWorkflow


class AgentGroundingError(RuntimeError):
    """Raised when an Agent reply was not produced through the required RAG tool."""


RagTool = Callable[[str], Awaitable[dict[str, object]]]


class AgentRuntime(Protocol):
    """Minimal Agent loop boundary used to keep default tests network-free."""

    async def run(
        self, *, question: str, rag_tool: RagTool, context: InvocationContext
    ) -> None: ...


class LangChainAgentRuntime:
    """Production LangChain v1 Agent loop with exactly one registered tool."""

    def __init__(
        self,
        model: BaseChatModel,
        *,
        invocation_logger: InvocationLogger,
        provider: str,
        model_name: str,
    ) -> None:
        self._model = model
        self._invocation_logger = invocation_logger
        self._provider = provider
        self._model_name = model_name

    async def run(
        self, *, question: str, rag_tool: RagTool, context: InvocationContext
    ) -> None:
        @tool
        async def answer_with_rag(question: str) -> dict[str, object]:
            """Answer a question only from indexed project documentation."""
            return await rag_tool(question)

        agent = create_agent(
            self._model,
            tools=[answer_with_rag],
            system_prompt=render_agent_system_prompt(),
        )
        callback = LangChainInvocationCallback(
            invocation_logger=self._invocation_logger,
            context=context,
            provider=self._provider,
            model=self._model_name,
        )
        await agent.ainvoke(
            {"messages": [{"role": "user", "content": question}]},
            config={"callbacks": [callback]},
        )


class AgentChatWorkflow:
    """Coordinates one Agent turn and returns only the captured typed RAG result."""

    def __init__(self, *, answer_rag: AnswerRagWorkflow, runtime: AgentRuntime) -> None:
        self._answer_rag = answer_rag
        self._runtime = runtime

    async def answer(
        self, *, question: str, options: QueryOptions, context: InvocationContext
    ) -> RagAnswer:
        captured: list[RagAnswer] = []

        async def answer_with_rag_tool(_: str) -> dict[str, object]:
            result = await self._answer_rag.answer(
                question=question, options=options, context=context
            )
            captured.append(result)
            return {
                "status": result.status,
                "answer": result.answer,
                "sources": [
                    {"document_id": source.document_id, "chunk_id": source.chunk_id, "source_path": source.source_path}
                    for source in result.sources
                ],
            }

        await self._runtime.run(
            question=question, rag_tool=answer_with_rag_tool, context=context
        )
        if len(captured) != 1:
            raise AgentGroundingError("The Agent did not use exactly one grounded RAG result.")
        return captured[0]
