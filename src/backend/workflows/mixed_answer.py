"""Mixed retrieval, single rerank, budgeted synthesis, and safe source projection."""

from typing import Protocol

from backend.core.contracts import (
    GraphContextReport,
    GraphEntityContext,
    GraphMatchReport,
    GraphRelationContext,
    QueryOptions,
    RagAnswer,
    RagSource,
    RagRetrievalError,
    RagSynthesisError,
    RetrievalReport,
)
from backend.logging import InvocationContext
from backend.rerankers import FallbackReranker
from backend.retrievers.mixed_retriever import (
    MixedRetriever,
    RetrievedGraphEntity,
    RetrievedGraphRelation,
)
from backend.workflows.context_budget import ContextBudgeter

_NO_MATCH = "No relevant project source was found for this question."


class AnswerGenerator(Protocol):
    async def generate(self, *, question: str, prompt: str) -> str: ...


class MixedAnswerWorkflow:
    def __init__(
        self,
        *,
        retriever: MixedRetriever,
        reranker: FallbackReranker,
        budgeter: ContextBudgeter,
        generator: AnswerGenerator,
    ) -> None:
        self._retriever = retriever
        self._reranker = reranker
        self._budgeter = budgeter
        self._generator = generator

    async def answer(
        self, *, question: str, options: QueryOptions, context: InvocationContext
    ) -> RagAnswer:
        del context
        try:
            retrieval = await self._retriever.retrieve(
                question=question, mode=options.retrieval_mode
            )
        except RagRetrievalError:
            raise
        except Exception as error:
            raise RagRetrievalError("The retrieval workflow is unavailable.") from error
        reranked = await self._reranker.rerank(
            question=question,
            contexts=retrieval.contexts,
            top_n=options.similarity_top_k,
        )
        budgeted = self._budgeter.build(
            question=question,
            contexts=reranked.contexts,
            entities=retrieval.entities,
            relations=retrieval.relations,
        )
        report = RetrievalReport(
            requested_mode=retrieval.diagnostics.requested_mode,
            effective_routes=retrieval.diagnostics.effective_routes,
            degraded=retrieval.diagnostics.degraded,
            reasons=retrieval.diagnostics.reasons,
        )
        degraded = report.degraded or reranked.report.degraded
        graph_context = self._graph_context(budgeted.entities, budgeted.relations)
        if not budgeted.contexts:
            return RagAnswer(
                "no_match",
                _NO_MATCH,
                (),
                degraded=degraded,
                retrieval=report,
                reranker=reranked.report,
                graph_context=graph_context,
            )
        try:
            answer = (await self._generator.generate(question=question, prompt=budgeted.prompt)).strip()
        except RagSynthesisError:
            raise
        except Exception as error:
            raise RagSynthesisError("The answer synthesis workflow is unavailable.") from error
        if not answer:
            raise RagSynthesisError("The answer model returned no text.")
        sources = tuple(
            RagSource(
                document_id=item.chunk.document_id,
                chunk_id=item.chunk.chunk_id,
                source_path=item.chunk.source_path,
                score=item.route_scores.get("direct"),
                text=item.chunk.text[:500],
                retrieval_paths=item.retrieval_paths,
                matched_logical_ids=item.matched_logical_ids,
                route_scores={str(route): score for route, score in item.route_scores.items()},
                graph_matches=tuple(
                    GraphMatchReport(
                        route=match.route,
                        kind=match.kind,
                        logical_id=match.logical_id,
                        origin=match.origin,
                        expanded_from=match.expanded_from,
                        vector_score=match.vector_score,
                    )
                    for match in item.graph_matches
                ),
            )
            for item in budgeted.contexts
        )
        return RagAnswer(
            "answered",
            answer,
            sources,
            degraded=degraded,
            retrieval=report,
            reranker=reranked.report,
            graph_context=graph_context,
        )

    @staticmethod
    def _graph_context(
        entities: tuple[RetrievedGraphEntity, ...],
        relations: tuple[RetrievedGraphRelation, ...],
    ) -> GraphContextReport | None:
        if not entities and not relations:
            return None
        return GraphContextReport(
            entities=tuple(
                GraphEntityContext(
                    entity_id=entity.entity_id,
                    display_name=entity.display_name,
                    entity_type=entity.entity_type,
                    description=entity.description,
                    degree=entity.degree,
                    origin=entity.origin,
                    expanded_from=entity.expanded_from,
                    vector_score=entity.vector_score,
                )
                for entity in entities
            ),
            relations=tuple(
                GraphRelationContext(
                    relation_id=relation.relation_id,
                    canonical_source=relation.canonical_source,
                    canonical_target=relation.canonical_target,
                    keywords=relation.keywords,
                    description=relation.description,
                    weight=relation.weight,
                    endpoint_degree=relation.endpoint_degree,
                    origin=relation.origin,
                    expanded_from=relation.expanded_from,
                    vector_score=relation.vector_score,
                )
                for relation in relations
            ),
        )
