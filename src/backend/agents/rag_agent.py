"""Stateless LangChain Agent restricted to the typed project RAG tool."""

from collections.abc import Awaitable, Callable
from typing import Protocol

from langchain.agents import create_agent
from langchain_core.language_models import BaseChatModel
from langchain_core.tools import tool

from backend.core.contracts import QueryOptions, RagAnswer
from backend.workflows.rag_answer import AnswerRagWorkflow

_SYSTEM_PROMPT = (
    "You are AnyRAG's grounded assistant. You must call answer_with_rag before responding. "
    "Use only the tool result. If it reports no_match, do not use general knowledge."
)


class AgentGroundingError(RuntimeError):
    """Raised when an Agent reply was not produced through the required RAG tool."""


RagTool = Callable[[str], Awaitable[dict[str, object]]]


class AgentRuntime(Protocol):
    """Minimal Agent loop boundary used to keep default tests network-free."""

    async def run(self, *, question: str, rag_tool: RagTool) -> None: ...


class LangChainAgentRuntime:
    """Production LangChain v1 Agent loop with exactly one registered tool."""

    def __init__(self, model: BaseChatModel) -> None:
        self._model = model

    async def run(self, *, question: str, rag_tool: RagTool) -> None:
        @tool
        async def answer_with_rag(question: str) -> dict[str, object]:
            """Answer a question only from indexed project documentation."""
            return await rag_tool(question)

        agent = create_agent(self._model, tools=[answer_with_rag], system_prompt=_SYSTEM_PROMPT)
        await agent.ainvoke({"messages": [{"role": "user", "content": question}]})


class AgentChatWorkflow:
    """Coordinates one Agent turn and returns only the captured typed RAG result."""

    def __init__(self, *, answer_rag: AnswerRagWorkflow, runtime: AgentRuntime) -> None:
        self._answer_rag = answer_rag
        self._runtime = runtime

    async def answer(self, *, question: str, options: QueryOptions) -> RagAnswer:
        captured: list[RagAnswer] = []

        async def answer_with_rag_tool(_: str) -> dict[str, object]:
            result = await self._answer_rag.answer(question=question, options=options)
            captured.append(result)
            return {
                "status": result.status,
                "answer": result.answer,
                "sources": [
                    {"document_id": source.document_id, "chunk_id": source.chunk_id, "source_path": source.source_path}
                    for source in result.sources
                ],
            }

        await self._runtime.run(question=question, rag_tool=answer_with_rag_tool)
        if len(captured) != 1:
            raise AgentGroundingError("The Agent did not use exactly one grounded RAG result.")
        return captured[0]
