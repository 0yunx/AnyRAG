# Multi-user workspace isolation

## Goal

Add a lightweight, resume-project-friendly multi-account login flow to AnyRAG
and make each authenticated account resolve to a server-owned workspace so
documents, retrieval, graph data, caches, files, and traces are isolated.

## Background

- AnyRAG currently builds one application service graph from one `WORKSPACE_ID`
  and every normal API route shares it.
- SQL repositories, Chroma/Qdrant adapters, Redis cache keys, and document files
  already carry workspace scope; the missing boundary is authenticated request
  routing to the correct workspace-bound service graph.
- The existing `ADMIN_API_TOKEN` protects operational endpoints and remains a
  separate deployment secret. Login account names do not grant admin access.
- The target is intentionally similar to LightRAG's static `AUTH_ACCOUNTS` and
  JWT flow. Persisted users, registration, membership tables, quotas, and a
  production identity platform are unnecessary for this resume project.

## Requirements

### Authentication configuration

- Read `AUTH_ACCOUNTS` as comma-separated `username:password` entries. Split
  each entry on the first colon so bcrypt values and passwords containing a
  colon remain valid; reject malformed or duplicate usernames at startup.
- Support plaintext development passwords and explicit `{bcrypt}` hashes.
- Require a non-empty `TOKEN_SECRET` whenever `AUTH_ACCOUNTS` is configured;
  sign and validate JWTs with a fixed secure algorithm.
- Read optional `AUTH_DEFAULT_ACCOUNT`. It must name a configured account and
  maps that account to the configured `WORKSPACE_ID`, preserving existing
  `default` workspace data without a storage migration.
- Permit only a small fixed public route set by default. Optional
  `WHITELIST_PATHS` entries may add exact paths or explicit `/*` prefixes; a
  custom-whitelisted business route runs explicitly as guest against the base
  workspace. A client-supplied workspace header or query parameter never
  grants access.

### Login and tokens

- Expose authentication configuration and login endpoints without requiring an
  existing token. Invalid credentials return one generic 401 response.
- When accounts are configured, issue a JWT containing `sub=<username>`,
  `role=user`, `exp`, and safe `metadata`.
- JWTs expire after 24 hours. A valid token with less than one hour remaining
  is renewed through `X-New-Token` on the response.
- When `AUTH_ACCOUNTS` is absent, requests run in public guest mode using the
  configured base workspace; the auth configuration endpoint also exposes a
  guest token for the browser client.
- Protect every non-public route when accounts are configured. Expired,
  malformed, unknown-account, and missing tokens return the same safe 401 shape.
- All configured accounts have the same normal-user permissions. The username
  `admin` is not special, and operational routes still require
  `ADMIN_API_TOKEN` in addition to normal request authentication.

### Workspace isolation

- Resolve workspace identity only from the validated principal. The account
  named by `AUTH_DEFAULT_ACCOUNT` uses the base `WORKSPACE_ID`; every other
  account receives a stable opaque workspace ID derived from its username.
- Select a workspace-bound `AppServices` graph at the API boundary. Concurrent
  requests from different accounts must never mutate a shared current-workspace
  variable.
- Keep SQL, vector, Redis, document-file, retrieval, reindex/GC, and trace paths
  bound to the selected workspace. Non-default invocation logs must use the
  same opaque workspace directory convention as uploaded documents.
- Existing default-workspace data is not copied or rewritten. It remains
  available only to `AUTH_DEFAULT_ACCOUNT`, or to guest mode when authentication
  is disabled.

### Browser flow

- Add a login screen for configured authentication. Store the JWT in
  `localStorage` and send it as `Authorization: Bearer <token>` on every API
  request.
- Replace the stored token whenever `X-New-Token` is returned. A protected 401
  clears the session and returns the browser to login.
- Show the current username and a logout command in the application shell.
  Login, logout, or account change clears TanStack Query state and remounts
  account-local in-memory views so one user's UI data is not shown to another.
- Preserve the existing `X-Admin-Token` feature-component behavior; never store
  the admin token in shared auth state.

## Acceptance Criteria

- [x] Plaintext and `{bcrypt}` accounts can log in; malformed configuration,
  duplicate accounts, invalid credentials, and an invalid default account have
  deterministic safe behavior.
- [x] With accounts configured, a protected request without a valid bearer
  token returns 401; public auth and safe health/documentation routes remain
  reachable.
- [x] Tokens contain the agreed claims, expire after 24 hours, and renew only
  during the final hour through `X-New-Token`.
- [x] Two configured users resolve to different immutable workspace service
  graphs, and API integration tests prove that one cannot list, read, query,
  mutate, delete, trace, reindex, or run maintenance against the other's data.
- [x] `AUTH_DEFAULT_ACCOUNT` sees existing base-workspace data while other
  accounts start in isolated workspaces without rewriting existing records.
- [x] Guest mode preserves the current unauthenticated single-workspace
  experience when `AUTH_ACCOUNTS` is absent.
- [x] The frontend gates protected routes behind login, injects bearer tokens,
  accepts renewed tokens, handles 401 logout, and clears account-local state on
  login/logout/account change.
- [x] Backend lint, type checks, and tests plus frontend format, lint, typecheck,
  tests, build, and desktop/mobile browser checks pass.

## Out of Scope

- Database user, session, membership, or role tables.
- Registration, password change/reset, account administration, lockout, or
  server-side token revocation.
- Workspace switching, shared workspaces, invitations, or cross-workspace admin
  content access.
- Personal access tokens, quotas, rate limits, billing, and full audit storage.
- Per-document ownership or ACLs; isolation is at the account workspace level.
- External OIDC, OAuth, SAML, or email identity flows.
