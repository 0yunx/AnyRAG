# Sparse relevance backend switch (BGE-M3 / BM25)

## Goal

Let operators choose, via `.env`, which sparse (lexical) relevance algorithm
AnyRAG uses alongside dense retrieval: the existing BGE-M3 learned-sparse
(lexical weights) channel **or** a classic BM25 channel based on jieba
("jb") tokenization. The two are mutually exclusive at runtime; both feed
the existing application-side RRF fusion unchanged.

## Background

- Today `HYBRID_SPARSE_ENABLED=true` forces BGE-M3 sparse: the local
  `BGEM3FlagModel` emits a sparse lexical-weights vector, stored in the
  Qdrant v2 `sparse` index; at query time BGE-M3 encodes the question into a
  sparse vector and `search_active_sparse_vectors` scores it in Qdrant.
- `composition.py` currently rejects `sparse_enabled` unless
  `EMBEDDING_BACKEND=local_bge_m3`, so OpenAI-compatible embeddings have no
  sparse channel at all.
- BM25 is text/token based, not a learned sparse vector. It needs a corpus
  of chunk texts and a tokenizer (jieba for Chinese; whitespace handles the
  latin remainder). It does **not** need Qdrant sparse vectors or BGE-M3.
- Spec contract `graph-retrieval-guidelines.md` says: only `composition.py`
  reads env; RRF never adds scores across vector spaces (rank-based RRF is
  fine). BM25 results must surface as `VectorSearchResult` to reuse RRF.

## Requirements

- New env `HYBRID_SPARSE_BACKEND` with values `bge_m3` (default) | `bm25`.
- `bge_m3` path stays byte-for-byte the current behavior.
- `bm25` path: jieba-tokenized BM25 over active chunk texts, emits
  `Sequence[VectorSearchResult]` consumed by `weighted_rrf`.
- `bm25` must NOT require `local_bge_m3` or Qdrant v2 sparse; it should work
  with `openai_compatible` embeddings too.
- Only `composition.py` reads the env; settings flow into `MixedRetriever`.

## Open questions (to resolve with user before implementation)

1. **BM25 corpus source & lifecycle.** Where do chunk texts come from at
   query time, and is the BM25 index built per-query or cached? (See Q1.)
2. **Indexing side.** Does BM25 need anything written at index time, or is
   it purely query-time over existing `ChunkRecord.text`?
3. **Tokenizer scope.** jieba only, or jieba + latin whitespace fallback?
   Custom dictionary support?
4. **Score normalization into RRF.** BM25 scores are unbounded; RRF is
   rank-based so raw scores are fine — confirm we do NOT normalize.
5. **Deprecation / coexistence.** Is `HYBRID_SPARSE_ENABLED` still the
   master switch and `HYBRID_SPARSE_BACKEND` only picks the algorithm when
   enabled? Or does `bm25` also gate sparse on its own?
6. **Failure mode.** If jieba is not installed, fail at startup
   (`RagConfigurationError`) or degrade to dense-only with a reason?
7. **Caching.** Reuse `retrieval_cache_version()` to invalidate a
   process-local BM25 index cache, or build fresh every query (simplest)?
8. **Test surface.** Which tests must be added/updated (retriever modes,
   composition validation, repository `list_active_chunks`)?

## Acceptance Criteria

- [ ] `.env` / `.env.example` document `HYBRID_SPARSE_BACKEND`.
- [ ] `bge_m3` backend is identical to today's behavior (no regression).
- [ ] `bm25` backend returns ranked chunks fused via the same RRF path.
- [ ] `bm25` works with `openai_compatible` embeddings (no BGE-M3 needed).
- [ ] Spec `graph-retrieval-guidelines.md` updated for the new env + BM25
      contract; only `composition.py` reads env.
- [ ] Retriever + composition + repository tests cover both backends.
- [ ] Open questions above are all resolved in `design.md`.
