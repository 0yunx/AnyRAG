# Retrieval Quality Guide

## Ranking

Recall at K measures how many expected evidence spans appear in the first K results.
Mean reciprocal rank rewards systems that place the first relevant result near the top.

## Context Budget

The context budget reserves answer tokens before fitting reranked source chunks.
Chunks that do not fit the remaining prompt budget are excluded from generation.

## Citations

A citation is correct when its source span overlaps the expected evidence span.
Citation scoring stays deterministic even when optional semantic evaluation is disabled.
