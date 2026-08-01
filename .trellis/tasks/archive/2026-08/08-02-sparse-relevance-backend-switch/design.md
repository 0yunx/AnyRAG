# Design — Sparse relevance backend switch (BGE-M3 / BM25)

> Status: **awaiting user approval**. No code written yet.

## 1. Decisions (from grill-me Q&A)

| # | Question | Decision |
|---|---|---|
| Q1 | BM25 corpus source & lifecycle | **B** — process-local BM25 index cache, invalidated by `retrieval_cache_version()` |
| Q2 | Indexing-side changes | **None** — BM25 reads existing `ChunkRecord.text`; no indexing/GC/persistence write changes |
| Q3 | Tokenizer scope | **B** — jieba + latin-identifier `[A-Za-z0-9_]+` whole-token + `.lower()` |
| Q4 | Score normalization into RRF | **A** — no normalization; BM25 raw score only enters `VectorSearchResult.score` for diagnostics; fusion uses rank only |
| Q5 | `HYBRID_SPARSE_ENABLED` vs `HYBRID_SPARSE_BACKEND` | **A** — `HYBRID_SPARSE_ENABLED` is the master switch; `HYBRID_SPARSE_BACKEND` picks algorithm, default `bge_m3` |
| Q6 | jieba missing failure mode | **B** — degrade to dense-only with a `direct_bm25_tokenizer_unavailable` reason at query time; no startup failure. jieba added to project deps via `uv add jieba` |
| Q7 | BM25 cache invalidation | **A** — reuse `repository.retrieval_cache_version()` |
| Q8 | Test surface | **A** — contract/regression/degradation tests only; no BM25 numerical-precision tests |

## 2. Configuration contract

```
HYBRID_SPARSE_ENABLED=true|false          # master switch (existing)
HYBRID_SPARSE_BACKEND=bge_m3|bm25          # algorithm; default bge_m3 (NEW)
```

Validation rules (composition.py, startup):
```
sparse_enabled=false                       -> no sparse channel (dense-only)         [unchanged]
sparse_enabled=true, backend=bge_m3       -> requires local_bge_m3 + Qdrant v2     [unchanged]
sparse_enabled=true, backend=bm25         -> no local_bge_m3 requirement; openai_compatible OK
```
Only `composition.py` reads env (per spec).

## 3. Data flow

### bge_m3 path (unchanged)
```
question -> BGE-M3 encode(include_sparse=True)
         -> dense vec + sparse vec
         -> Qdrant dense search  +  Qdrant sparse search (search_active_sparse_vectors)
         -> weighted_rrf(dense, sparse)
```

### bm25 path (new)
```
question ---------------------------------------> AsyncBm25Scorer.search(query_text)
         -> (cache_version unchanged? reuse index : rebuild from list_active_chunks())
         -> jieba+latin tokenize question
         -> BM25 score over cached corpus -> top_k ranked
         -> Sequence[VectorSearchResult]  (score = raw BM25, for diagnostics only)
         -> weighted_rrf(dense, sparse_bm25)   [same RRF as bge_m3 path]
```
- BM25 does NOT call BGE-M3 sparse encode (`include_sparse=False`), so it works
  with `openai_compatible` embeddings too.
- jieba missing -> scorer raises a typed internal error caught in retriever,
  sparse tuple becomes () and reason `direct_bm25_tokenizer_unavailable` is
  appended; dense-only result returned.

## 4. File change manifest

### NEW `src/backend/retrievers/bm25_scorer.py`
- `class AsyncBm25Scorer(repository)`
- `async def search(*, query_text, top_k) -> Sequence[VectorSearchResult]`
- internal: lazy `import jieba`; `_Bm25Tokenizer` (jieba + `[A-Za-z0-9_]+` + lower);
  `_Bm25Index` (corpus tokens, df, idf, doc_len, avgdl, k1=1.5, b=0.75);
  cache keyed by `_cached_version` from `repository.retrieval_cache_version()`.
- raises `Bm25TokenizerUnavailable` if jieba import fails (caught by retriever).

### `src/backend/persistence/graph_repository.py`
- NEW `async def list_active_chunks(self) -> Sequence[tuple[str, str]]`
  Returns `(chunk_id, text)` for all active chunks in this workspace.
  Reuses `_active_chunk_owner_statements` with `select(ChunkRecord.chunk_id, ChunkRecord.text)`.

### `src/backend/retrievers/mixed_retriever.py`
- `RetrievalSettings` += `sparse_backend: Literal["bge_m3","bm25"] = "bge_m3"`
- `MixedRetriever.__init__` += optional `bm25_scorer: AsyncBm25Scorer | None = None`
- `retrieve`: when `sparse_backend=="bm25"`, set `include_sparse=False` (skip
  BGE-M3 sparse encode) and pass `question` to `_direct_hybrid_route`.
- `_direct_hybrid_route` += `query_text: str` param; `search_sparse()` dispatches:
  `bge_m3` -> `search_active_sparse_vectors(sparse_embedding)` (unchanged);
  `bm25` -> `self._bm25_scorer.search(query_text=query_text)`.
- catch `Bm25TokenizerUnavailable` -> sparse=() + reason.

### `src/backend/composition.py`
- `HybridRetrievalSettings` += `sparse_backend: Literal["bge_m3","bm25"]`
- parse `HYBRID_SPARSE_BACKEND` (default `bge_m3`, validated against literal).
- relax validation: only `backend=bge_m3` requires `local_bge_m3`.
- construct `AsyncBm25Scorer(repository)` when `sparse_enabled and backend==bm25`;
  pass into `MixedRetriever` + `RetrievalSettings.sparse_backend`.

### `.env` / `.env.example`
- document `HYBRID_SPARSE_BACKEND=bge_m3` (default) under the HYBRID block.

### `.trellis/spec/backend/graph-retrieval-guidelines.md`
- document the new env + BM25 contract (rank-only RRF, no cross-space score
  addition, composition-only env reads).

## 5. Dependencies
- `jieba==0.42.1` already added via `uv add jieba` (in pyproject.toml + uv.lock).
- Not a global hard dep: only imported when `backend=bm25`.

## 6. Acceptance / test plan (per Q8-A)
- composition: `bm25`+`openai_compatible` OK; `bge_m3`+non-local still errors;
  jieba missing -> query degrades (not startup).
- retriever: `bm25` hybrid returns RRF-fused result with BM25 sparse recall;
  `bge_m3` regression unchanged.
- repository: `list_active_chunks()` returns only active, workspace-scoped.
