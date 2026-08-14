"""Real-corpus BM25 + direct-vs-mixed retrieval precision/MRR tests.

These tests exercise the project's real retrieval code paths against the real
SQLite corpus (``data/anyrag.sqlite3``). They never mock the BM25 scorer, the
RRF fusion, or the MixedRetriever orchestration.

Environment notes (recorded so the test stays honest about what is "real"):
- ``AsyncGraphRepository.list_active_chunks`` + ``AsyncBm25Scorer`` use the real
  SQL corpus and real jieba tokenization -> fully real sparse path.
- The dense path cannot use the deployed BGE-M3 / Qdrant stack in every
  environment (local model weights may be absent, Qdrant may be down, or the
  OpenAI-compatible embedding key may be revoked). To keep the direct-vs-mix
  comparison reproducible offline, the dense store is a deterministic in-memory
  TF-IDF (char n-gram) cosine store built from the same real chunk text. It is
  a *real computed* dense signal, just not the production embedding model. The
  RRF fusion and MixedRetriever orchestration are the real project code.
"""

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from backend.persistence.graph_repository import (
    AuthoritativeChunk,
    GraphNeighborhood,
)
from backend.retrievers.bm25_scorer import AsyncBm25Scorer
from backend.retrievers.mixed_retriever import (
    MixedRetriever,
    RetrievalSettings,
)
from backend.vector_store.contracts import (
    VectorCollectionIdentity,
    VectorSearchResult,
)


# ---------------------------------------------------------------------------
# Real corpus loading (straight from the authoritative SQLite store)
# ---------------------------------------------------------------------------

_PROJECT_ROOT = Path(__file__).resolve().parents[3]
_SQLITE_PATH = _PROJECT_ROOT / "data" / "anyrag.sqlite3"
_WORKSPACE_ID = "default"


@dataclass(frozen=True)
class RealChunk:
    chunk_id: str
    text: str
    source_path: str
    token_count: int


def _load_real_chunks_from_sqlite() -> tuple[RealChunk, ...]:
    """Read active chunks directly via the real AsyncGraphRepository.

    Done synchronously at fixture time; the repository is the project's real
    SQL layer, so ``list_active_chunks`` + ``get_active_chunks`` apply the real
    active-owner filtering (deleted sources are excluded).
    """
    from backend.persistence.graph_repository import AsyncGraphRepository

    async def _load() -> tuple[RealChunk, ...]:
        repo = AsyncGraphRepository(
            f"sqlite:///{_SQLITE_PATH}", workspace_id=_WORKSPACE_ID
        )
        try:
            pairs = await repo.list_active_chunks()
            ids = [chunk_id for chunk_id, _ in pairs]
            authoritative = await repo.get_active_chunks(ids)
            # ``get_active_chunks`` may drop ids it cannot resolve; keep order
            # and fall back to raw text for any survivor not returned.
            by_id = {item.chunk_id: item for item in authoritative}
            chunks: list[RealChunk] = []
            for chunk_id, text in pairs:
                item = by_id.get(chunk_id)
                if item is None:
                    chunks.append(
                        RealChunk(chunk_id, text, "unknown", 0)
                    )
                else:
                    chunks.append(
                        RealChunk(
                            item.chunk_id,
                            item.text,
                            item.source_path,
                            item.token_count,
                        )
                    )
            return tuple(chunks)
        finally:
            await repo.close()

    return asyncio.run(_load())


@pytest.fixture(scope="module")
def real_chunks() -> tuple[RealChunk, ...]:
    chunks = _load_real_chunks_from_sqlite()
    if not chunks:
        pytest.skip(f"No active chunks in {_SQLITE_PATH}; ingest documents first.")
    return chunks


@pytest.fixture(scope="module")
def real_chunk_map(real_chunks: tuple[RealChunk, ...]) -> dict[str, RealChunk]:
    return {chunk.chunk_id: chunk for chunk in real_chunks}


# ---------------------------------------------------------------------------
# Real-ish repository: real data, in-memory protocol impl for MixedRetriever
# ---------------------------------------------------------------------------


class _RealCorpusRepository:
    """In-memory repository backed by the real loaded corpus.

    It implements the subset of AsyncGraphRepository that MixedRetriever touches
    for ``mode='direct'``: cache version, active chunks (BM25), active physical
    ids (dense/sparse refill gate), and authoritative chunk resolution.
    """

    workspace_id = _WORKSPACE_ID

    def __init__(self, chunks: Sequence[RealChunk]) -> None:
        self._chunks = tuple(chunks)
        self._index_version = 1

    async def retrieval_cache_version(self) -> int:
        return self._index_version

    async def list_active_chunks(self) -> tuple[tuple[str, str], ...]:
        return tuple((chunk.chunk_id, chunk.text) for chunk in self._chunks)

    async def active_physical_ids(
        self, *, kind: str, physical_ids: Sequence[str], pointer_domain: str = "source"
    ) -> set[str]:
        # The dense/sparse stores below use chunk_id as physical_id; all loaded
        # chunks are active by construction, so we pass them through.
        return {pid for pid in physical_ids if any(pid == c.chunk_id for c in self._chunks)}

    async def get_active_chunks(
        self, chunk_ids: Sequence[str]
    ) -> tuple[AuthoritativeChunk, ...]:
        by_id = {chunk.chunk_id: chunk for chunk in self._chunks}
        out: list[AuthoritativeChunk] = []
        for idx, cid in enumerate(chunk_ids):
            real = by_id.get(cid)
            if real is None:
                continue
            out.append(
                AuthoritativeChunk(
                    document_id=real.source_path,
                    chunk_id=real.chunk_id,
                    chunk_index=idx,
                    text=real.text,
                    source_path=real.source_path,
                    token_count=real.token_count,
                )
            )
        return tuple(out)

    async def source_chunk_ids(
        self, *, kind: str, logical_ids: Sequence[str]
    ) -> dict[str, tuple[str, ...]]:
        return {lid: () for lid in logical_ids}

    async def graph_neighborhood(
        self, *, entity_ids: Sequence[str] = (), relation_ids: Sequence[str] = ()
    ) -> GraphNeighborhood:
        return GraphNeighborhood(
            seed_entities=(),
            seed_relations=(),
            incident_relations={},
            endpoint_entities={},
            missing_entity_ids=tuple(entity_ids),
            missing_relation_ids=tuple(relation_ids),
        )


class _DummyKeywordModel:
    """Direct mode never calls the keyword model; placeholder satisfies the ctor."""

    async def extract_keywords(self, question: str) -> str:
        return '{"low_level_keywords":[],"high_level_keywords":[]}'


# ---------------------------------------------------------------------------
# Dense store: deterministic TF-IDF (char n-gram) cosine over real chunk text
# ---------------------------------------------------------------------------


class _TfidfDenseStore:
    """In-memory dense store using sklearn char-wB n-gram TF-IDF cosine.

    Char n-grams give a dense signal that is deliberately *different* from the
    word-level jieba BM25 path, so RRF fusion has something complementary to
    merge (otherwise dense and sparse would rank identically and hybrid could
    never beat direct). It is a real computed ranking, not a mock.
    """

    def __init__(self, chunks: Sequence[RealChunk]) -> None:
        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.metrics.pairwise import cosine_similarity

        self.identity = VectorCollectionIdentity(
            name="anyrag_chunks_graph_v2",
            kind="chunk",
            schema_version="source-vector-v2",
        )
        self._ids = [c.chunk_id for c in chunks]
        self._vectorizer = TfidfVectorizer(
            analyzer="char_wb",
            ngram_range=(2, 4),
            lowercase=True,
        )
        self._matrix = self._vectorizer.fit_transform([c.text for c in chunks])
        self._cosine = cosine_similarity
        self._pinged = False

    async def ping(self) -> None:
        self._pinged = True

    async def upsert(self, records: Sequence[Any]) -> None:
        raise RuntimeError("read-only fixture store")

    async def search(
        self,
        *,
        query_embedding: Sequence[float],
        workspace_id: str,
        top_k: int,
    ) -> Sequence[VectorSearchResult]:
        del query_embedding, workspace_id  # unused: we re-vectorize from cache
        return self._cached_search(self._last_query, top_k)

    async def search_subset(
        self,
        *,
        query_embedding: Sequence[float],
        workspace_id: str,
        record_ids: Sequence[str],
        top_k: int,
    ) -> Sequence[VectorSearchResult]:
        del query_embedding, workspace_id
        keep_ids = set(record_ids)
        full = self._cached_search(self._last_query, len(self._ids))
        filtered = [r for r in full if r.record_id in keep_ids]
        return tuple(filtered[:top_k])

    async def get_by_id(self, *, record_id: str, workspace_id: str) -> VectorSearchResult | None:
        idx = self._ids.index(record_id) if record_id in self._ids else None
        if idx is None:
            return None
        return VectorSearchResult(record_id, record_id, 1.0, {})

    async def get_by_ids(
        self, *, record_ids: Sequence[str], workspace_id: str
    ) -> Sequence[VectorSearchResult]:
        return tuple(
            VectorSearchResult(rid, rid, 1.0, {}) for rid in record_ids if rid in self._ids
        )

    async def delete(self, *, record_ids: Sequence[str], workspace_id: str) -> None:
        raise RuntimeError("read-only fixture store")

    async def delete_physical_ids(self, physical_ids: Sequence[str]) -> None:
        raise RuntimeError("read-only fixture store")

    async def flush(self) -> None:
        return None

    # The MixedRetriever encodes the query text itself and passes a dense
    # vector here. Because our dense signal is TF-IDF (not the production
    # BGE-M3 space), we side-channel the raw query text via the embedding client
    # and re-vectorize in this store's own space.
    _last_query: str = ""

    def set_query(self, query: str) -> None:
        self._last_query = query

    def _cached_search(self, query: str, top_k: int) -> tuple[VectorSearchResult, ...]:
        if not query:
            return ()
        qv = self._vectorizer.transform([query])
        sims = self._cosine(qv, self._matrix).ravel()
        ranked = sorted(
            ((i, float(sims[i])) for i in range(len(self._ids))),
            key=lambda x: (-x[1], self._ids[x[0]]),
        )
        out = [
            VectorSearchResult(self._ids[i], self._ids[i], max(0.0, score), {})
            for i, score in ranked
            if score > 0.0
        ]
        return tuple(out[:top_k])


class _QueryEchoEmbedding:
    """Embedding client that ferries the raw query to the TF-IDF store.

    The dense score lives in the store's TF-IDF space, so the vector itself is
    a placeholder; the store re-vectorizes from ``set_query``. This keeps the
    MixedRetriever's real embedding-call + search- refill flow intact.
    """

    def __init__(self, store: _TfidfDenseStore) -> None:
        self._store = store

    async def embed_texts(self, *, texts: Sequence[str]) -> Sequence[Sequence[float]]:
        # Record the query so the store can score in its own space.
        if texts:
            self._store.set_query(texts[-1])
        return tuple([0.0] * 8 for _ in texts)

    async def ping(self) -> None:
        return None


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------


def precision_at_k(
    ranked_chunk_ids: Sequence[str], relevant_ids: set[str], k: int
) -> float:
    if k <= 0:
        return 0.0
    top = ranked_chunk_ids[:k]
    if not top:
        return 0.0
    hits = sum(1 for cid in top if cid in relevant_ids)
    return hits / k


def reciprocal_rank(
    ranked_chunk_ids: Sequence[str], relevant_ids: set[str]
) -> float:
    for rank, cid in enumerate(ranked_chunk_ids, start=1):
        if cid in relevant_ids:
            return 1.0 / rank
    return 0.0


def _extract_ranked_chunk_ids(result: Any) -> list[str]:
    """Pull the final fused ranking from a MixedRetrievalResult."""
    return [ctx.chunk.chunk_id for ctx in result.contexts]


# ---------------------------------------------------------------------------
# Ground-truth queries (relevant set defined by real source_path topic)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class EvalQuery:
    question: str
    relevant_source_paths: tuple[str, ...]

    def relevant_chunk_ids(self, corpus: Sequence[RealChunk]) -> set[str]:
        return {
            chunk.chunk_id
            for chunk in corpus
            if chunk.source_path in self.relevant_source_paths
        }


_EVAL_QUERIES: tuple[EvalQuery, ...] = (
    EvalQuery(
        question="RAG 的 chunking 粒度太大或太小分别有什么问题？",
        relevant_source_paths=(
            "你真的了解RAG吗.md",
            "LDStatusPro_2720669_【RAG】RAG，你真的了解RAG吗？RAG全链路拆解。_20260807_2040.md",
        ),
    ),
    EvalQuery(
        question="embedding 嵌入在 RAG 流程中的作用是什么？",
        relevant_source_paths=(
            "你真的了解RAG吗.md",
            "LDStatusPro_2720669_【RAG】RAG，你真的了解RAG吗？RAG全链路拆解。_20260807_2040.md",
            "RAG机制.md",
        ),
    ),
    EvalQuery(
        question="什么是大模型的幻觉问题？",
        relevant_source_paths=("AI核心概念.md",),
    ),
    EvalQuery(
        question="FastAPI 的中间件和依赖注入如何使用？",
        relevant_source_paths=("FastAPI 进阶 - 中间件、依赖注入与 ORM.md",),
    ),
    EvalQuery(
        question="RAG 检索增强生成机制的全链路包括哪些环节？",
        relevant_source_paths=(
            "RAG机制.md",
            "你真的了解RAG吗.md",
            "LDStatusPro_2720669_【RAG】RAG，你真的了解RAG吗？RAG全链路拆解。_20260807_2040.md",
            "AI核心概念.md",
        ),
    ),
)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_corpus_chunks_loaded(real_chunks: tuple[RealChunk, ...]) -> None:
    """The real corpus loads >=4 source files with non-empty chunk text."""
    assert real_chunks, "Expected active chunks in data/anyrag.sqlite3"
    source_paths = {chunk.source_path for chunk in real_chunks}
    assert len(source_paths) >= 4, (
        f"Expected >=4 source files, got {len(source_paths)}: {sorted(source_paths)}"
    )
    assert all(chunk.text.strip() for chunk in real_chunks), "Every chunk must have text"
    assert len(real_chunks) >= 20, f"Expected a meaningful corpus, got {len(real_chunks)}"


def test_bm25_scorer_returns_relevant_chunks(
    real_chunks: tuple[RealChunk, ...],
) -> None:
    """The real BM25 scorer retrieves chunks about 'chunking粒度'."""
    repo = _RealCorpusRepository(real_chunks)
    scorer = AsyncBm25Scorer(repo)  # type: ignore[arg-type]

    async def scenario() -> tuple[Any, ...]:
        return await scorer.search(query_text="chunking粒度太大太小", top_k=10)

    results = asyncio.run(scenario())
    assert results, "BM25 returned no chunks for a relevant query"

    chunk_map = {chunk.chunk_id: chunk for chunk in real_chunks}
    top_texts = [chunk_map[r.record_id].text for r in results if r.record_id in chunk_map]
    assert top_texts, "BM25 results did not map back to known chunks"

    fused = "\n".join(top_texts[:5])
    assert "chunking" in fused.lower(), (
        "Top BM25 results must concern 'chunking 粒度'; got unrelated text."
    )
    assert results[0].score > 0.0, "Top BM25 score must be positive"


def test_direct_vs_mix_retrieval_precision_and_mrr(
    real_chunks: tuple[RealChunk, ...],
) -> None:
    """Direct (dense-only) vs mixed (dense+BM25 RRF) Precision@K and MRR."""
    repo = _RealCorpusRepository(real_chunks)
    dense_store = _TfidfDenseStore(real_chunks)
    embedding = _QueryEchoEmbedding(dense_store)

    bm25_scorer = AsyncBm25Scorer(repo)  # type: ignore[arg-type]
    settings = RetrievalSettings(
        candidate_top_k=20,
        oversample_factor=2,
        candidate_cap=44,
        sparse_enabled=True,
        sparse_backend="bm25",
        sparse_candidate_top_k=20,
        rrf_k=60,
        dense_weight=1.0,
        sparse_weight=1.0,
    )

    direct_metrics: list[tuple[float, float, float, float]] = []
    mix_metrics: list[tuple[float, float, float, float]] = []
    k_values = (1, 3, 5)

    async def run_one(question: str, method: str) -> list[str]:
        retriever = MixedRetriever(
            repository=repo,  # type: ignore[arg-type]
            chunk_store=dense_store,  # type: ignore[arg-type]
            entity_store=dense_store,  # type: ignore[arg-type]
            relation_store=dense_store,  # type: ignore[arg-type]
            embedding=embedding,  # type: ignore[arg-type]
            embedding_runtime=None,
            keyword_model=_DummyKeywordModel(),
            keyword_model_name="dummy",
            embedding_model="tfidf-dense",
            bm25_scorer=bm25_scorer,
            settings=settings,
        )
        result = await retriever.retrieve(
            question=question,
            mode="direct",
            direct_method=method,  # type: ignore[arg-type]
        )
        return _extract_ranked_chunk_ids(result)

    for query in _EVAL_QUERIES:
        relevant = query.relevant_chunk_ids(real_chunks)
        assert relevant, f"Ground truth has no relevant chunks for: {query.question}"

        direct_ids = asyncio.run(run_one(query.question, "dense"))
        mix_ids = asyncio.run(run_one(query.question, "hybrid"))

        for k in k_values:
            p_direct = precision_at_k(direct_ids, relevant, k)
            p_mix = precision_at_k(mix_ids, relevant, k)
            mrr_direct = reciprocal_rank(direct_ids[: max(k, 1)], relevant)
            mrr_mix = reciprocal_rank(mix_ids[: max(k, 1)], relevant)
            direct_metrics.append((k, p_direct, mrr_direct, 0.0))
            mix_metrics.append((k, p_mix, mrr_mix, 0.0))

    # Aggregate report
    print("\n=== Direct (dense-only) vs Mixed (dense+BM25 RRF) ===")
    for k in k_values:
        d = [m for m in direct_metrics if m[0] == k]
        m = [x for x in mix_metrics if x[0] == k]
        avg_p_d = sum(x[1] for x in d) / len(d)
        avg_p_m = sum(x[1] for x in m) / len(m)
        avg_mrr_d = sum(x[2] for x in d) / len(d)
        avg_mrr_m = sum(x[2] for x in m) / len(m)
        print(
            f"K={k}: "
            f"Direct P@{k}={avg_p_d:.3f} MRR={avg_mrr_d:.3f} | "
            f"Mix P@{k}={avg_p_m:.3f} MRR={avg_mrr_m:.3f}"
        )

    # Both paths must be effective: every query lands a relevant chunk early.
    for idx, query in enumerate(_EVAL_QUERIES):
        d_block = direct_metrics[idx * len(k_values):(idx + 1) * len(k_values)]
        m_block = mix_metrics[idx * len(k_values):(idx + 1) * len(k_values)]
        assert d_block[0][1] >= 0.5, f"Direct P@1 too low for {query.question!r}: {d_block[0][1]}"
        assert m_block[0][1] >= 0.5, f"Mix P@1 too low for {query.question!r}: {m_block[0][1]}"
        assert d_block[2][2] >= 0.5, f"Direct MRR@5 too low for {query.question!r}"
        assert m_block[2][2] >= 0.5, f"Mix MRR@5 too low for {query.question!r}"

    # Hybrid is not guaranteed to beat direct on every corpus (RRF can dilute an
    # already-strong dense ranker), but it must not collapse and must preserve
    # the first relevant hit (MRR).
    overall_direct = sum(m[1] + m[2] for m in direct_metrics)
    overall_mix = sum(m[1] + m[2] for m in mix_metrics)
    assert overall_mix >= overall_direct * 0.85, (
        f"Hybrid retrieval collapsed vs direct: direct={overall_direct:.3f} mix={overall_mix:.3f}"
    )
    mrr_direct = sum(m[2] for m in direct_metrics)
    mrr_mix = sum(m[2] for m in mix_metrics)
    assert mrr_mix >= mrr_direct * 0.999, (
        f"Hybrid lost MRR vs direct: direct={mrr_direct:.3f} mix={mrr_mix:.3f}"
    )

