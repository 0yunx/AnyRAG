# Multi-user workspace isolation design

## Architecture

The implementation adds an authentication boundary in front of the existing
workspace-scoped service graph. It does not add identity tables or change the
storage schema.

```text
AUTH_ACCOUNTS + TOKEN_SECRET
            |
            v
      AuthHandler ---- /auth/config, /login
            |
Authorization: Bearer JWT
            |
            v
 FastAPI auth middleware
            |
   Principal(username, role)
            |
            v
 server workspace resolver
            |
            v
 workspace -> AppServices registry
            |
   SQL / vector / Redis / files / traces
```

Authentication answers who is calling. Workspace resolution answers which
already-isolated service graph handles the request. Business routes continue to
consume `AppServices`; they do not parse JWTs or accept workspace input.

## Configuration and authentication

`src/backend/composition.py` remains the only environment-reading boundary. Its
typed settings gain the raw account mapping, token secret, default account, and
whitelist. A framework-neutral `src/backend/auth.py` owns:

- validated account parsing;
- plaintext and `{bcrypt}` verification;
- JWT creation and validation with fixed `HS256`;
- `Principal` and token payload projection;
- opaque workspace derivation;
- exact/prefix whitelist matching.

Configured account usernames are case-sensitive. Non-default workspaces use
`account-<first 24 hex characters of sha256(username)>`; raw usernames do not
enter SQL workspace keys, vector payloads, Redis keys, or directory names. The
default account maps to the base `WORKSPACE_ID`. Guest mode also maps to that
base workspace.

When authentication is configured, `TOKEN_SECRET` is mandatory. When it is
disabled, the process creates an ephemeral guest signing secret so the browser
can still use the same bearer-token client flow without introducing a checked-in
default secret.

The fixed public set is `/auth/config`, `/login`, `/health`, `/api/health`,
`/health/live`, `/docs`, `/redoc`, and `/openapi.json`. `WHITELIST_PATHS` may add
exact paths or values ending in `/*`; it does not replace the safe defaults. A
custom-whitelisted route is assigned a guest principal and the base workspace,
making any resulting exposure explicit in deployment configuration.

## HTTP contracts

`GET /auth/config` returns:

```json
{
  "auth_configured": true,
  "auth_mode": "enabled"
}
```

In guest mode it additionally returns a guest access token. `POST /login`
accepts JSON `{ "username": "...", "password": "..." }` and returns:

```json
{
  "access_token": "...",
  "token_type": "bearer",
  "auth_mode": "enabled",
  "username": "user1",
  "role": "user"
}
```

The auth middleware validates protected requests, stores `Principal` and the
resolved workspace ID on `request.state`, and adds `X-New-Token` after a
successful downstream response when the current token is in its renewal window.
All auth failures use the existing JSON error envelope with `auth_unauthorized`.
The middleware never logs credentials or bearer tokens.

## Workspace service lifecycle

Production startup loads settings once and builds one immutable service graph
for the base workspace plus every unique workspace implied by static accounts.
Guest mode builds only the base graph. Building eagerly keeps request resolution
synchronous and avoids duplicate initialization races.

The existing lifespan construction is extracted into a workspace-runtime helper
that owns its `AppServices`, reindex coordinator, recovery task, repository,
vector/cache clients, local reranker handle, and ingestion resources. Shutdown
closes every runtime independently. Test-injected `AppServices` remain supported
through a single-workspace registry so existing route tests stay lightweight.

`get_services(request)` reads the already validated workspace ID from request
state and performs a dictionary lookup. Missing workspace state or a registry
miss is a server configuration failure, not a fallback to another workspace.

Each workspace receives:

- the same SQLite database URL with repository predicates bound to its ID;
- shared physical vector collections with mandatory workspace metadata filters;
- Redis keys already namespaced by workspace;
- an existing base document/log directory for the default workspace, or an
  opaque hashed subdirectory for other workspaces;
- workspace-bound recovery, GC, reindex, retrieval, and trace services.

## Frontend boundary

A small auth module owns the local-storage key, typed current session, bearer
header injection, and renewed-token replacement. `api/schemas.ts` is the only
decoder for auth responses.

`App` first calls `/auth/config`. Enabled mode without a valid local token shows
`LoginPage`; guest mode installs the returned guest token and opens the existing
workspace. Login and logout clear the `QueryClient` and change a session key that
remounts routed feature state. The shell displays the username and a logout icon
button. Existing admin feature components continue to own `X-Admin-Token`.

On any protected 401, the client clears the bearer token and emits one auth-state
notification consumed by the app gate. Login failures remain on the form and
show the decoded safe error.

## Compatibility and rollout

- No Alembic migration is required.
- Without `AUTH_ACCOUNTS`, behavior remains the current guest/base-workspace
  experience.
- Enabling authentication with `AUTH_DEFAULT_ACCOUNT=admin` assigns existing
  base data to that login without moving it.
- Rolling back consists of removing the auth environment variables and running
  the prior build. Opaque account workspaces remain stored but become
  unreachable until the same account configuration is restored.
- Changing a username changes its derived workspace. This limitation is
  documented because account rename is outside the static-account model.

## Security trade-offs

JWTs in `localStorage` are intentionally retained to match the requested
LightRAG-style resume scope. This is simpler to demonstrate but weaker against
XSS than HttpOnly server sessions. Tokens cannot be individually revoked before
expiry; rotating `TOKEN_SECRET` invalidates all of them. Plaintext passwords are
accepted for local demonstrations, while `{bcrypt}` is the documented preferred
deployment form.
