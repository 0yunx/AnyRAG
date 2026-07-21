# AnyRAG retrieval evaluation

This directory contains the fixed `rag-v1` evaluation corpus, gold source spans, offline observations, and deliberately saved baselines.

## Metric definitions

- `Recall@K`: for each answerable question, the fraction of gold source spans overlapped by the first K reranked candidates; the reported value is the macro average.
- `MRR`: macro average reciprocal rank of the first candidate overlapping any gold span.
- `no_result_rate`: fraction of all cases with no budgeted context. This is descriptive; use `no_result_accuracy` to judge expected answerable/unanswerable behavior.
- `citation_correctness`: macro average fraction of returned citations overlapping gold spans. An answerable case with no citation scores zero.

Intervals are half-open: a candidate hits gold when paths match and `candidate.start < gold.end` and `gold.start < candidate.end`. Exact chunk IDs are diagnostics, not gold labels, so a chunking-policy change does not invalidate the dataset.

## Offline harness

The fixture run validates dataset loading, metric formulas, comparison, and report serialization without providers or network. It does not measure embedding or reranker quality.

```powershell
$env:PYTHONPATH="src"
uv run python -m backend.evaluation run --fixture --dataset evals/datasets/rag-v1.jsonl
```

## Actual retrieval baseline

Upload and index `evals/corpus/retrieval-guide.md` and `operations-guide.md` under those exact file names, start the local API, then run:

```powershell
$env:PYTHONPATH="src"
uv run --extra evaluation python -m backend.evaluation run `
  --base-url http://127.0.0.1:8000 `
  --dataset evals/datasets/rag-v1.jsonl `
  --output evals/results/current.json `
  --baseline evals/baselines/provider-v1.json
```

Use `--save-baseline <path>` only when deliberately accepting a new baseline. Version one reports regression direction but does not fail CI.

## Ragas

Add `--ragas` to an explicit provider-backed run. Ragas uses the configured OpenAI-compatible LLM and records context precision with reference plus faithfulness. It is not imported by the default evaluator or pytest path, except for its dedicated compatibility smoke test.

Ragas `0.4.3` currently imports a removed optional VertexAI module with modern LangChain. `backend.evaluation.ragas_adapter` contains a narrow compatibility layer equivalent to upstream PR #2769. Remove it after an upstream fixed release is pinned.
