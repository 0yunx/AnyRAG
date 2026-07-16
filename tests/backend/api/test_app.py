"""API tests exercise injected services only; they never construct providers or stores."""

from dataclasses import dataclass

from fastapi.testclient import TestClient

from backend.agents.rag_agent import AgentChatWorkflow, RagTool
from backend.api.app import AppServices, create_app
from backend.core.contracts import (
    QueryOptions,
    RagAnswer,
    RagSource,
    RagSynthesisError,
    RerankerNetworkError,
    RerankerServiceError,
)
from backend.logging import InvocationContext


@dataclass
class FakeAnswerWorkflow:
    result: RagAnswer | Exception

    async def answer(
        self, *, question: str, options: QueryOptions, context: InvocationContext
    ) -> RagAnswer:
        assert context.trace_id
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class ToolCallingRuntime:
    async def run(
        self, *, question: str, rag_tool: RagTool, context: InvocationContext
    ) -> None:
        assert context.trace_id
        await rag_tool(question)


def _answer() -> RagAnswer:
    return RagAnswer("answered", "Grounded answer", [RagSource("doc", "chunk", "guide.md", 0.7, "excerpt")])


def _client(answer: RagAnswer | Exception) -> TestClient:
    rag = FakeAnswerWorkflow(answer)
    agent = AgentChatWorkflow(answer_rag=rag, runtime=ToolCallingRuntime())
    return TestClient(
        create_app(AppServices(answer_rag=rag, chat_agent=agent, rerank_candidate_top_k=20))
    )


def test_agent_chat_returns_grounded_sources_and_request_id() -> None:
    response = _client(_answer()).post("/agent/chat", json={"question": "What is indexed?", "similarity_top_k": 2})

    assert response.status_code == 200
    assert response.json()["sources"][0]["source_path"] == "guide.md"
    assert response.headers["X-Request-ID"]


def test_agent_chat_rejects_invalid_input_and_maps_unavailable_failure() -> None:
    invalid = _client(_answer()).post("/agent/chat", json={"question": ""})
    unavailable = _client(RagSynthesisError("provider payload must remain private")).post("/rag/ask", json={"question": "What is indexed?"})

    assert invalid.status_code == 422
    assert invalid.json()["error"]["code"] == "validation_error"
    assert unavailable.status_code == 503
    assert unavailable.json()["error"]["code"] == "rag_unavailable"


def test_routes_reject_final_count_above_reranker_candidates() -> None:
    client = _client(_answer())

    direct = client.post("/rag/ask", json={"question": "What is indexed?", "similarity_top_k": 21})
    agent = client.post("/agent/chat", json={"question": "What is indexed?", "similarity_top_k": 21})

    assert direct.status_code == 422
    assert agent.status_code == 422
    assert direct.json()["error"]["code"] == "rerank_candidate_limit_exceeded"


def test_routes_map_distinct_reranker_failures_without_exposing_details() -> None:
    network = _client(RerankerNetworkError("private network detail")).post(
        "/rag/ask", json={"question": "What is indexed?"}
    )
    service = _client(RerankerServiceError("private provider detail")).post(
        "/agent/chat", json={"question": "What is indexed?"}
    )

    assert network.status_code == 503
    assert network.json()["error"]["code"] == "reranker_network_unavailable"
    assert "private" not in network.text
    assert service.status_code == 503
    assert service.json()["error"]["code"] == "reranker_service_unavailable"
    assert "private" not in service.text
