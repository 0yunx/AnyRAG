"""LlamaIndex query orchestration mapped to project-owned answer DTOs."""

from collections.abc import Callable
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

_NO_MATCH_MESSAGE = "No relevant project source was found for this question."
_MAX_EXCERPT_LENGTH = 500


class AnswerRagWorkflow(Protocol):
    """Narrow asynchronous port consumed by API and LangChain Agent layers."""

    async def answer(self, *, question: str, options: QueryOptions) -> RagAnswer: ...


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
    ) -> None:
        self._index = index
        self._llm = llm
        self._reranker_factory = reranker_factory
        self._rerank_candidate_top_k = rerank_candidate_top_k

    async def answer(self, *, question: str, options: QueryOptions) -> RagAnswer:
        if not question.strip() or options.similarity_top_k < 1:
            raise RagRetrievalError("Question and retrieval limit must be valid.")
        try:
            query_engine = self._index.as_query_engine(
                llm=self._llm,
                similarity_top_k=self._rerank_candidate_top_k,
                node_postprocessors=[self._reranker_factory(options.similarity_top_k)],
            )
            response = await query_engine.aquery(question)
        except TransportError as error:
            raise RerankerNetworkError("The reranker network request could not complete.") from error
        except ApiError as error:
            raise RerankerServiceError("The reranker service could not complete the request.") from error
        except RagRetrievalError:
            raise
        except Exception as error:
            raise RagSynthesisError("The RAG query could not complete.") from error
        sources = tuple(self._source_from_node(source_node) for source_node in response.source_nodes)
        if not sources:
            return RagAnswer(status="no_match", answer=_NO_MATCH_MESSAGE, sources=())
        answer_text = getattr(response, "response", None)
        if not isinstance(answer_text, str):
            raise RagSynthesisError("The RAG query returned an unsupported response type.")
        answer = answer_text.strip()
        if not answer:
            raise RagSynthesisError("The RAG query returned no answer text.")
        return RagAnswer(status="answered", answer=answer, sources=sources)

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
