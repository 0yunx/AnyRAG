# Observability and multi-user foundation

## Goal

Make AnyRAG diagnosable without exposing source content or personal data, and
make its existing workspace-scoped storage contracts enforceable for real
authenticated users and tenants.

## Background

- This is roadmap stage 8 and follows the completed Qdrant and Redis
  infrastructure work.
- The work is split into two independently deliverable children:
  `07-26-phoenix-openinference-observability` and
  `07-26-multi-user-workspace-isolation`.
- The repository already carries `workspace_id` through most SQL, vector, and
  cache boundaries, but production composition still binds one configured
  workspace and there is no user or workspace-membership model.
- Request IDs and local JSON invocation records exist, but they are not a full
  distributed trace and current trace detail may retain questions and answers.

## Requirements

- Deliver observability and multi-user isolation as separate rollout units.
- Preserve the local JSON channel as an audit and degraded-operation path.
- Treat privacy-safe telemetry, workspace authorization, and cross-user data
  isolation as release-blocking requirements.
- Preserve default-workspace compatibility while existing data is migrated.
- Do not weaken existing SQL, Qdrant, Redis, ingestion, deletion, or recovery
  isolation contracts.

## Acceptance Criteria

- [ ] Both child tasks have reviewed PRDs, designs, implementation plans, and
  focused acceptance tests before implementation starts.
- [ ] The observability child can be enabled or disabled without changing RAG
  correctness or making Phoenix a runtime availability dependency.
- [ ] The multi-user child proves that an authenticated principal cannot read,
  mutate, delete, reindex, or infer another workspace's data.
- [ ] Cross-child review verifies that trace and audit attributes use safe
  principal/workspace identifiers and do not expose raw source text, prompts,
  answers, credentials, or personal data by default.
- [ ] Rollout and rollback preserve the existing default workspace until its
  data is explicitly assigned or migrated.

## Out of Scope

- Coupling observability availability to request success.
- Storing authentication secrets, raw prompts, or raw document contents in
  Phoenix as the default behavior.
- Enterprise identity-provider features that are not required by the selected
  authentication boundary.
