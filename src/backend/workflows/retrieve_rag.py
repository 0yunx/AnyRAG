"""Independent retrieval, reranking, and prompt-budget workflow."""

from dataclasses import dataclass
from typing import Literal, Protocol

from backend.core.contracts import (
    ContextBudgetReport,
    QueryOptions,
    RagRetrievalError,
    RerankCandidateLimitError,
    RerankerReport,
    RetrievalCandidateReport,
    RetrievalReport,
    VectorRecallItem,
)
from backend.logging import InvocationContext
from backend.rerankers import FallbackReranker
from backend.retrievers.mixed_retriever import (
    DirectRetrievalMethod,
    MixedRetrievalResult,
    RetrievalMode,
    RawVectorRecall,
    RetrievedContext,
    RetrievedGraphEntity,
    RetrievedGraphRelation,
)
from backend.workflows.context_budget import ContextBudgeter


class RetrievalEngine(Protocol):
    async def retrieve(
        self,
        *,
        question: str,
        mode: RetrievalMode,
        candidate_top_k: int | None = None,
        direct_method: DirectRetrievalMethod = "hybrid",
    ) -> MixedRetrievalResult: ...


@dataclass(frozen=True)
class RagRetrievalResult:
    status: Literal["matched", "no_match"]
    vector_recall: tuple[VectorRecallItem, ...]
    candidates: tuple[RetrievalCandidateReport, ...]
    prompt: str
    contexts: tuple[RetrievedContext, ...]
    entities: tuple[RetrievedGraphEntity, ...]
    relations: tuple[RetrievedGraphRelation, ...]
    retrieval: RetrievalReport
    reranker: RerankerReport
    budget: ContextBudgetReport

    @property
    def degraded(self) -> bool:
        return self.retrieval.degraded or self.reranker.degraded


class RetrieveRagWorkflow:
    def __init__(
        self,
        *,
        retriever: RetrievalEngine,
        reranker: FallbackReranker,
        budgeter: ContextBudgeter,
    ) -> None:
        self._retriever = retriever
        self._reranker = reranker
        self._budgeter = budgeter

    async def retrieve(
        self, *, question: str, options: QueryOptions, context: InvocationContext
    ) -> RagRetrievalResult:
        del context
        if options.candidate_top_k is not None and (
            options.similarity_top_k > options.candidate_top_k
        ):
            raise RerankCandidateLimitError(
                "The requested final count exceeds the candidate count."
            )
        try:
            retrieval = await self._retriever.retrieve(
                question=question,
                mode=options.retrieval_mode,
                candidate_top_k=options.candidate_top_k,
                direct_method=options.direct_method,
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
            client_max_input_tokens=options.max_input_tokens,
        )
        retrieval_report = RetrievalReport(
            requested_mode=retrieval.diagnostics.requested_mode,
            effective_routes=retrieval.diagnostics.effective_routes,
            degraded=retrieval.diagnostics.degraded,
            reasons=retrieval.diagnostics.reasons,
        )
        return RagRetrievalResult(
            status="matched" if budgeted.contexts else "no_match",
            vector_recall=self._vector_recall(retrieval.vector_recall),
            candidates=self._candidate_reports(
                retrieval.contexts,
                reranked.contexts,
                budgeted.contexts,
            ),
            prompt=budgeted.prompt,
            contexts=budgeted.contexts,
            entities=budgeted.entities,
            relations=budgeted.relations,
            retrieval=retrieval_report,
            reranker=reranked.report,
            budget=ContextBudgetReport(
                server_max_input_tokens=budgeted.server_max_input_tokens,
                requested_max_input_tokens=budgeted.requested_max_input_tokens,
                reserved_answer_tokens=budgeted.reserved_answer_tokens,
                available_prompt_tokens=budgeted.budget,
                used_input_tokens=budgeted.input_tokens,
            ),
        )

    @staticmethod
    def _vector_recall(
        candidates: tuple[RawVectorRecall, ...],
    ) -> tuple[VectorRecallItem, ...]:
        return tuple(
            VectorRecallItem(
                route=candidate.route,
                record_kind=("chunk" if candidate.route == "direct" else candidate.route),
                record_id=candidate.record_id,
                rank=candidate.rank,
                score=candidate.score,
                source_chunk_ids=candidate.source_chunk_ids,
                method=candidate.method,
                rrf_contribution=candidate.rrf_contribution,
            )
            for candidate in candidates
        )

    @staticmethod
    def _candidate_reports(
        candidates: tuple[RetrievedContext, ...],
        reranked: tuple[RetrievedContext, ...],
        included: tuple[RetrievedContext, ...],
    ) -> tuple[RetrievalCandidateReport, ...]:
        post_ranks = {
            context.chunk.chunk_id: rank for rank, context in enumerate(reranked, start=1)
        }
        included_ids = {context.chunk.chunk_id for context in included}
        reports: list[RetrievalCandidateReport] = []
        for default_rank, candidate in enumerate(candidates, start=1):
            chunk_id = candidate.chunk.chunk_id
            pre_rank = candidate.pre_rerank_rank or default_rank
            post_rank = post_ranks.get(chunk_id)
            is_included = chunk_id in included_ids
            exclusion_reason = None
            if post_rank is None:
                exclusion_reason = "rerank_not_selected"
            elif not is_included:
                exclusion_reason = "context_budget"
            reports.append(
                RetrievalCandidateReport(
                    document_id=candidate.chunk.document_id,
                    chunk_id=chunk_id,
                    source_path=candidate.chunk.source_path,
                    start_offset=candidate.chunk.start_offset,
                    end_offset=candidate.chunk.end_offset,
                    excerpt=candidate.chunk.text[:500],
                    pre_rerank_rank=pre_rank,
                    post_rerank_rank=post_rank,
                    rank_change=(pre_rank - post_rank if post_rank is not None else None),
                    duplicate_occurrences=candidate.duplicate_occurrences,
                    retrieval_paths=tuple(candidate.retrieval_paths),
                    route_scores={
                        str(route): score for route, score in candidate.route_scores.items()
                    },
                    included_in_context=is_included,
                    exclusion_reason=exclusion_reason,  # type: ignore[arg-type]
                    spans=candidate.chunk.spans,
                )
            )
        return tuple(reports)
