"""LlamaIndex query orchestration mapped to project-owned answer DTOs."""

from collections.abc import Callable
from time import perf_counter
from typing import Protocol

from cohere.core.api_error import ApiError
from httpx import TransportError
from llama_index.core import VectorStoreIndex
from llama_index.core.llms.llm import LLM
from llama_index.core.postprocessor.types import BaseNodePostprocessor

from backend.core.contracts import (
    QueryOptions,
    RagAnswer,
    RagRetrievalError,
    RagSource,
    RagSynthesisError,
    RerankerNetworkError,
    RerankerServiceError,
)
from backend.logging import InvocationContext, InvocationLogger

_NO_MATCH_MESSAGE = "No relevant project source was found for this question."
_MAX_EXCERPT_LENGTH = 500


class AnswerRagWorkflow(Protocol):
    """Narrow asynchronous port consumed by API and LangChain Agent layers."""

    async def answer(
        self, *, question: str, options: QueryOptions, context: InvocationContext
    ) -> RagAnswer: ...


RerankerFactory = Callable[[int], BaseNodePostprocessor]


class LlamaIndexAnswerWorkflow:
    """Owns query-engine construction while keeping provider setup in composition."""

    def __init__(
        self,
        *,
        index: VectorStoreIndex,
        llm: LLM,
        reranker_factory: RerankerFactory,
        rerank_candidate_top_k: int,
        invocation_logger: InvocationLogger,
        provider: str,
        model: str,
    ) -> None:
        self._index = index
        self._llm = llm
        self._reranker_factory = reranker_factory
        self._rerank_candidate_top_k = rerank_candidate_top_k
        self._invocation_logger = invocation_logger
        self._provider = provider
        self._model = model

    async def answer(
        self, *, question: str, options: QueryOptions, context: InvocationContext
    ) -> RagAnswer:
        invocation = self._invocation_logger.start(
            context=context,
            component="llamaindex",
            operation="rag_query",
            provider=self._provider,
            model=self._model,
        )
        started = perf_counter()
        stages: list[dict[str, object]] = []
        if not question.strip() or options.similarity_top_k < 1:
            invocation.fail(
                stage="validation",
                code="rag_retrieval_invalid",
                error_type="RagRetrievalError",
                retryable=False,
                message={"question": question, "stages": stages},
            )
            raise RagRetrievalError("Question and retrieval limit must be valid.")
        stage = "query_engine_creation"
        try:
            query_engine = self._index.as_query_engine(
                llm=self._llm,
                similarity_top_k=self._rerank_candidate_top_k,
                node_postprocessors=[self._reranker_factory(options.similarity_top_k)],
            )
            query_started = perf_counter()
            stages.append({"name": "question_processing", "duration_ms": round((query_started - started) * 1000)})
            stage = "query_execution"
            response = await query_engine.aquery(question)
            mapping_started = perf_counter()
            stages.append({"name": "answer_generation", "duration_ms": round((mapping_started - query_started) * 1000)})
        except TransportError as error:
            invocation.fail(
                stage="rerank",
                code="reranker_network_unavailable",
                error_type=type(error).__name__,
                retryable=True,
                message={"question": question, "stages": stages},
            )
            raise RerankerNetworkError("The reranker network request could not complete.") from error
        except ApiError as error:
            invocation.fail(
                stage="rerank",
                code="reranker_service_unavailable",
                error_type=type(error).__name__,
                retryable=True,
                message={"question": question, "stages": stages},
            )
            raise RerankerServiceError("The reranker service could not complete the request.") from error
        except RagRetrievalError as error:
            invocation.fail(
                stage=stage,
                code="rag_retrieval_failed",
                error_type=type(error).__name__,
                retryable=True,
                message={"question": question, "stages": stages},
            )
            raise
        except Exception as error:
            invocation.fail(
                stage=stage,
                code="rag_synthesis_failed",
                error_type=type(error).__name__,
                retryable=True,
                message={"question": question, "stages": stages},
            )
            raise RagSynthesisError("The RAG query could not complete.") from error
        try:
            sources = tuple(self._source_from_node(source_node) for source_node in response.source_nodes)
            stages.append({"name": "citation_mapping", "duration_ms": round((perf_counter() - mapping_started) * 1000)})
        except RagRetrievalError as error:
            invocation.fail(
                stage="source_mapping",
                code="rag_source_mapping_failed",
                error_type=type(error).__name__,
                retryable=False,
                message={"question": question, "stages": stages},
            )
            raise
        if not sources:
            no_match_answer = RagAnswer(status="no_match", answer=_NO_MATCH_MESSAGE, sources=())
            invocation.succeed(
                stage="completed",
                message={"question": question},
                result={
                    "status": no_match_answer.status,
                    "content": no_match_answer.answer,
                    "sources": [],
                    "source_count": 0,
                    "stages": stages,
                },
            )
            return no_match_answer
        answer_text = getattr(response, "response", None)
        if not isinstance(answer_text, str):
            invocation.fail(
                stage="answer_mapping",
                code="rag_response_invalid",
                error_type="RagSynthesisError",
                retryable=False,
                message={"question": question, "stages": stages},
            )
            raise RagSynthesisError("The RAG query returned an unsupported response type.")
        normalized_answer = answer_text.strip()
        if not normalized_answer:
            invocation.fail(
                stage="answer_mapping",
                code="rag_response_empty",
                error_type="RagSynthesisError",
                retryable=False,
                message={"question": question, "stages": stages},
            )
            raise RagSynthesisError("The RAG query returned no answer text.")
        result = RagAnswer(status="answered", answer=normalized_answer, sources=sources)
        invocation.succeed(
            stage="completed",
            message={"question": question},
            result={
                "status": result.status,
                "content": result.answer,
                "sources": [
                    {
                        "document_id": source.document_id,
                        "chunk_id": source.chunk_id,
                        "source_path": source.source_path,
                        "score": source.score,
                        "excerpt": source.text,
                    }
                    for source in result.sources
                ],
                "source_count": len(result.sources),
                "stages": stages,
            },
        )
        return result

    @staticmethod
    def _source_from_node(source_node: object) -> RagSource:
        node = getattr(source_node, "node", None)
        if node is None:
            raise RagRetrievalError("The RAG source node is missing.")
        metadata = getattr(node, "metadata", None)
        if not isinstance(metadata, dict):
            raise RagRetrievalError("The RAG source is missing safe metadata.")
        document_id = metadata.get("document_id")
        source_path = metadata.get("source_path")
        chunk_id = getattr(node, "node_id", None)
        if not isinstance(document_id, str) or not document_id:
            raise RagRetrievalError("The RAG source is missing a document identifier.")
        if not isinstance(source_path, str) or not source_path:
            raise RagRetrievalError("The RAG source is missing a source path.")
        if not isinstance(chunk_id, str) or not chunk_id:
            raise RagRetrievalError("The RAG source is missing stable provenance.")
        content = node.get_content()
        score = getattr(source_node, "score", None)
        return RagSource(
            document_id=document_id,
            chunk_id=chunk_id,
            source_path=source_path,
            score=score if isinstance(score, float) else None,
            text=content[:_MAX_EXCERPT_LENGTH],
        )
