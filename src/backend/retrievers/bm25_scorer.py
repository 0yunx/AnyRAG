"""Application-side BM25 sparse relevance backend.

Selected by ``HYBRID_SPARSE_BACKEND=bm25``. It scores raw chunk text with a
classic Okapi BM25 model over jieba-tokenized Chinese plus whole-token latin
identifiers. Results surface as :class:`VectorSearchResult` so the existing
rank-based RRF fusion in :mod:`backend.retrievers.graph_retrieval` is reused
unchanged; the raw BM25 score only travels in ``score`` for diagnostics and
never participates in cross-space score addition.

The corpus is read from the SQL-authoritative ``ChunkRecord.text`` via
``AsyncGraphRepository.list_active_chunks``. A process-local index is cached
and invalidated by ``retrieval_cache_version``, so reindex/GC automatically
rebuilds it. This module never mutates generations, evidence, pointers, or
vector records, and never touches the Qdrant learned-sparse vector index.
"""

import asyncio
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
import math
import re

from backend.persistence.graph_repository import AsyncGraphRepository
from backend.vector_store.contracts import VectorSearchResult


class Bm25TokenizerUnavailable(RuntimeError):
    """Raised when jieba is missing and the BM25 backend cannot tokenize."""


_LATIN_TOKEN = re.compile(r"[A-Za-z0-9_]+")
# BM25 tuning; Okapi defaults. Tunable constants kept module-level for clarity.
_BM25_K1 = 1.5
_BM25_B = 0.75


def _tokenize(text: str) -> tuple[str, ...]:
    """Tokenize one chunk/query into lowercase tokens.

    Latin identifiers (``[A-Za-z0-9_]+``) are kept whole so ``BGE-M3`` and
    ``bge_m3`` match; the Chinese remainder is segmented by jieba. The result
    is a bag of tokens; order and position are irrelevant to BM25.
    """
    try:
        import jieba  # type: ignore[import-untyped]
    except ImportError as error:  # pragma: no cover - degraded path
        raise Bm25TokenizerUnavailable(
            "The bm25 sparse backend requires the jieba package."
        ) from error

    tokens: list[str] = [match.lower() for match in _LATIN_TOKEN.findall(text)]
    remainder = _LATIN_TOKEN.sub(" ", text)
    for raw in jieba.cut(remainder, cut_all=False):
        token = raw.strip()
        if token:
            tokens.append(token.lower())
    return tuple(tokens)


@dataclass(frozen=True)
class _Bm25Index:
    chunk_ids: tuple[str, ...]
    term_frequencies: tuple[Counter, ...]
    doc_lengths: tuple[int, ...]
    document_frequency: dict[str, int]
    inverse_document_frequency: dict[str, float]
    average_doc_length: float

    def score(self, query_tokens: Sequence[str]) -> list[tuple[str, float]]:
        scores: list[tuple[str, float]] = []
        for index, chunk_id in enumerate(self.chunk_ids):
            tf = self.term_frequencies[index]
            doc_len = self.doc_lengths[index]
            denom_base = _BM25_K1 * (
                1 - _BM25_B + _BM25_B * doc_length_factor(doc_len, self.average_doc_length)
            )
            total = 0.0
            for term in query_tokens:
                frequency = tf.get(term, 0)
                if frequency == 0:
                    continue
                idf = self.inverse_document_frequency.get(term, 0.0)
                if idf <= 0.0:
                    continue
                total += idf * (frequency * (_BM25_K1 + 1)) / (frequency + denom_base)
            if total > 0.0:
                scores.append((chunk_id, total))
        return scores


def doc_length_factor(doc_len: int, average_doc_length: float) -> float:
    if average_doc_length <= 0:
        return 1.0
    return doc_len / average_doc_length


def _build_index(chunks: Sequence[tuple[str, str]]) -> _Bm25Index:
    chunk_ids: list[str] = []
    term_frequencies: list[Counter] = []
    doc_lengths: list[int] = []
    document_frequency: dict[str, int] = {}
    for chunk_id, text in chunks:
        tokens = _tokenize(text or "")
        chunk_ids.append(chunk_id)
        counter = Counter(tokens)
        term_frequencies.append(counter)
        doc_lengths.append(len(tokens))
        for term in counter:
            document_frequency[term] = document_frequency.get(term, 0) + 1
    total_documents = len(chunk_ids)
    inverse_document_frequency: dict[str, float] = {}
    if total_documents > 0:
        for term, frequency in document_frequency.items():
            inverse_document_frequency[term] = math.log(
                1.0 + (total_documents - frequency + 0.5) / (frequency + 0.5)
            )
    average_doc_length = (sum(doc_lengths) / total_documents) if total_documents else 0.0
    return _Bm25Index(
        chunk_ids=tuple(chunk_ids),
        term_frequencies=tuple(term_frequencies),
        doc_lengths=tuple(doc_lengths),
        document_frequency=document_frequency,
        inverse_document_frequency=inverse_document_frequency,
        average_doc_length=average_doc_length,
    )


class AsyncBm25Scorer:
    """Process-local BM25 scorer backed by SQL-authoritative chunk text."""

    def __init__(self, repository: AsyncGraphRepository) -> None:
        self._repository = repository
        self._cached_index: _Bm25Index | None = None
        self._cached_version: int | None = None
        self._rebuild_lock = asyncio.Lock()

    async def search(self, *, query_text: str, top_k: int) -> Sequence[VectorSearchResult]:
        if top_k < 1:
            return ()
        index = await self._current_index()
        if not index.chunk_ids:
            return ()
        query_tokens = await asyncio.to_thread(_tokenize, query_text or "")
        if not query_tokens:
            return ()
        scored = index.score(query_tokens)
        scored.sort(key=lambda item: (-item[1], item[0]))
        return tuple(
            VectorSearchResult(
                record_id=chunk_id,
                physical_id=chunk_id,
                score=score,
                metadata={},
                embedding=None,
                sparse_embedding=None,
            )
            for chunk_id, score in scored[:top_k]
        )

    async def _current_index(self) -> _Bm25Index:
        version = await self._repository.retrieval_cache_version()
        if self._cached_index is not None and self._cached_version == version:
            return self._cached_index
        async with self._rebuild_lock:
            # Re-check under the lock: another task may have rebuilt while we waited.
            version = await self._repository.retrieval_cache_version()
            if self._cached_index is not None and self._cached_version == version:
                return self._cached_index
            chunks = await self._repository.list_active_chunks()
            # Build off the event loop: jieba tokenizes the whole corpus synchronously.
            index = await asyncio.to_thread(_build_index, chunks)
            self._cached_index = index
            self._cached_version = version
            return index
