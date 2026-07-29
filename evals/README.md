# AnyRAG retrieval evaluation

This directory contains the fixed `rag-v1` evaluation corpus, gold source spans, offline observations, and deliberately saved baselines.

## Metric definitions

- `Recall@K`: for each answerable question, the fraction of gold source spans overlapped by the first K reranked candidates; the reported value is the macro average.
- `Precision@K`: macro average fraction of the first K ranks that newly match a gold span; the denominator remains K when fewer results are returned.
- `NDCG@K`: macro average discounted gain with binary relevance; each gold span contributes at most once, so duplicate candidates cannot inflate the score.
- `MRR`: macro average reciprocal rank of the first candidate overlapping any gold span.
- `no_result_rate`: fraction of all cases with no budgeted context. This is descriptive; use `no_result_accuracy` to judge expected answerable/unanswerable behavior.
- `citation_correctness`: macro average fraction of returned citations overlapping gold spans. An answerable case with no citation scores zero.

Markdown intervals are half-open: a candidate hits gold when paths match and `candidate.start < gold.end` and `gold.start < candidate.end`. PDF and CSV evidence instead matches one-based `page_number` or physical `row_number`. Exact chunk IDs are diagnostics, not gold labels, so a chunking-policy change does not invalidate the dataset.

`pdf-provenance.pdf` and `csv-provenance.csv` are synthetic, non-sensitive fixtures generated for this repository. They contain only the short English statements used by the two provenance cases and carry no third-party source license.

Precision/NDCG plus page/row provenance use metric schema `rag-retrieval-v3` and result schema `anyrag-evaluation-result-v3`; older baselines must not be compared as if they used the same metric set or overlap semantics.

## Offline harness

The fixture run validates dataset loading, metric formulas, comparison, and report serialization without providers or network. It does not measure embedding or reranker quality.

```powershell
$env:PYTHONPATH="src"
uv run python -m backend.evaluation run --fixture --dataset evals/datasets/rag-v1.jsonl
```

## Actual retrieval baseline

Upload and index the four answerable corpus files under their exact names (`retrieval-guide.md`, `operations-guide.md`, `pdf-provenance.pdf`, and `csv-provenance.csv`), start the local API, then run:

```powershell
$env:PYTHONPATH="src"
uv run --extra evaluation python -m backend.evaluation run `
  --base-url http://127.0.0.1:8000 `
  --dataset evals/datasets/rag-v1.jsonl `
  --output evals/results/current.json `
  --baseline evals/baselines/provider-v1.json
```

Use `--save-baseline <path>` only when deliberately accepting a new baseline. Version one reports regression direction but does not fail CI.

Run the same dataset once for each `--profile`: `direct-dense`,
`direct-sparse`, `direct-hybrid`, `legacy-mix`, `hybrid-mix`, and
`hybrid-mix-rerank`. The first three derive direct-route order from decoded
Dense/Sparse diagnostics; mix profiles use pre-rerank or post-rerank order as
named. `legacy-mix` requires a server restarted with
`HYBRID_SPARSE_ENABLED=false`; learned-sparse profiles require it to be `true`.
Every report records the selected evaluation profile plus the server's
embedding backend, immutable vector profile, model revision, and RRF settings.

The offline perf command keeps Markdown comparable to its archived baseline and records representative PDF/CSV preparation separately:

```powershell
$env:PYTHONPATH="src"
uv run python -m backend.evaluation perf `
  --baseline .trellis/tasks/archive/2026-07/07-24-unified-parser-core/perf-baseline.json `
  --output .trellis/tasks/07-26-text-pdf-parser/perf-results.json
```

## Ragas

Add `--ragas` to an explicit provider-backed run. Ragas uses the configured OpenAI-compatible LLM and records context precision with reference plus faithfulness. It is not imported by the default evaluator or pytest path, except for its dedicated compatibility smoke test.

Ragas `0.4.3` currently imports a removed optional VertexAI module with modern LangChain. `backend.evaluation.ragas_adapter` contains a narrow compatibility layer equivalent to upstream PR #2769. Remove it after an upstream fixed release is pinned.
