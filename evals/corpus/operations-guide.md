# Evaluation Operations Guide

## Request Limits

Questions are limited to four thousand characters at the HTTP boundary.
The requested final result count cannot exceed the effective candidate count.

## Baselines

Every evaluation result records the dataset hash and metric schema version.
The first release reports regressions without failing continuous integration.

## Semantic Evaluation

Ragas context precision and faithfulness are optional auxiliary metrics.
The evaluator model identity is recorded without storing credentials or provider payloads.
