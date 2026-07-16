"""Grounding prompt for the stateless LangChain RAG Agent."""

from typing import cast

from langchain_core.messages import SystemMessage
from langchain_core.prompts import ChatPromptTemplate

AGENT_RAG_PROMPT = ChatPromptTemplate.from_messages(
    [
        (
            "system",
            "You are AnyRAG's grounded assistant. You must call answer_with_rag before "
            "responding. Use only the tool result. If it reports no_match, do not use "
            "general knowledge.",
        )
    ]
)


def render_agent_system_prompt() -> SystemMessage:
    """Render the template into the system-message shape accepted by create_agent."""
    return cast(SystemMessage, AGENT_RAG_PROMPT.format_messages()[0])
