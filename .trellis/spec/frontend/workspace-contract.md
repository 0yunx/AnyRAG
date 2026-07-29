# Frontend Workspace Contract

## 1. Scope / Trigger

Apply this contract when changing the application shell, primary navigation, retrieval conversation, API documentation iframe, or administrator routes. It prevents debugging tools from crowding the normal user workspace and prevents unsupported LightRAG features from appearing as empty UI.

## 2. Signatures

The public frontend routes are:

```text
/documents
/retrieval
/api
/admin/traces
/admin/reranker
/admin/operations
```

Compatibility redirects are `/query -> /retrieval` and `/api-docs -> /api`. The shell passes `Outlet` context `{ theme: "light" | "dark" }` to the API documentation page.

Retrieval uses these decoded client methods:

```ts
api.ask(mode, question, similarityTopK, retrievalMode)
api.retrieve(question, similarityTopK, retrievalMode, candidateTopK, maxInputTokens)
api.auth.config()
api.auth.login(username, password)
```

`api.ask` owns the user-facing conversation. `api.retrieve` remains an internal diagnostic capability and is not a primary route.

## 3. Contracts

- Normal navigation contains only `文档`, `检索`, and `API`.
- Administrator navigation contains only `调用记录`, `本地排序器`, and `运行维护`.
- The emerald administrator control enters `/admin/traces` and returns to the last in-memory normal route.
- Retrieval turns stay in component memory and are never written to browser storage.
- Enter submits a retrieval turn only outside IME composition; candidate
  confirmation must never submit or clear the query.
- Retrieval diagnostics render only fields present in the decoded response;
  requested modes must not be presented as inferred effective routes.
- Administrator tokens stay in the owning feature component and are sent only as `X-Admin-Token` to protected endpoints.
- `App` resolves `/auth/config` before mounting routes. Enabled mode without a
  stored user session renders login; disabled mode stores the returned guest
  token and opens the existing workspace.
- `api/auth.ts` owns `anyrag-auth-session`. `client.ts` injects
  `Authorization`, replaces tokens from `X-New-Token`, and emits one
  unauthorized event after protected 401 responses.
- The shared transport captures the bearer token used by each request. A
  response may renew or clear the stored session only while that captured token
  still matches the current session, so a stale response from a previous
  account cannot mutate the new account.
- Only a decoded `auth_unauthorized` error clears the bearer session.
  `admin_unauthorized` remains a feature-local administrator error and must not
  log out the authenticated user.
- Login, logout, unauthorized responses, and account changes clear TanStack
  Query state and remount routed in-memory feature state. Retrieval turns are
  never copied into local storage.
- The shell shows the username and an icon logout command. `X-Admin-Token`
  remains separate feature-local state and never enters auth session storage.
- Administrator lists retain decoded cached data when a background refresh
  fails and show the refresh error without replacing the usable list.
- The Knowledge Graph tab is absent until a real graph browsing API exists.
- All network responses are decoded by Zod in `api/schemas.ts` before features consume them.
- API documentation iframe lifecycle handlers are bound during render/commit,
  before a cached same-origin document can complete loading.

## 4. Validation & Error Matrix

| Condition | Required behavior |
| --- | --- |
| Unsupported frontend route | Redirect to `/documents` |
| Legacy `/query` or `/api-docs` | Redirect to the compatible current route |
| Ask request fails | Keep the question, show an inline safe error, allow retry with captured settings |
| Retrieval diagnostics omitted | Do not infer or display an effective route |
| Trace background refresh fails | Keep cached traces visible and show a non-blocking error |
| API docs unavailable | Show retry and a new-window `/docs` fallback |
| Missing graph browsing API | Do not render a tab, route, placeholder, or mock graph |
| `401 admin_unauthorized` | Render the decoded backend error; keep the bearer session |
| Authentication configuration unavailable | Keep routes unmounted; show retry |
| Enabled auth without a stored user token | Show the login form |
| Invalid login | Keep form values and show the safe server error |
| Current-session request returns `401 auth_unauthorized` | Clear auth/query state and return to login |
| Previous-session request returns 401 or `X-New-Token` | Reject/complete that caller without mutating the current session |
| Current-session response contains `X-New-Token` | Replace only the stored bearer token |

## 5. Good / Base / Bad Cases

- Good: a successful ask renders the real answer, sources, and an optional expandable diagnostics section.
- Base: an empty retrieval page shows the composer plus a disabled history control describing the missing SQL history backend.
- Bad: storing turns in `localStorage`, exposing all administrator tools as primary tabs, or inventing a graph page without an API.
- Good: login mounts a username-keyed route tree; logout clears server cache and
  in-memory feature state before showing login again.
- Base: auth is disabled; a guest token uses the same client transport without
  showing a redundant login form.
- Bad: components call `fetch` directly, parse JWT claims, accept a workspace
  selector, or store `X-Admin-Token` beside the bearer token.

## 6. Tests Required

- Shell tests assert the exact normal/admin navigation sets, administrator round trip, legacy redirects, theme persistence, and no Knowledge Graph entry.
- Retrieval tests assert captured RAG/Agent settings, IME-safe Enter handling,
  success, inline failure/retry, response-backed diagnostics, disabled history,
  and in-memory clearing.
- API docs tests assert OpenAPI availability probing, iframe theme updates,
  early load handling, load failure retry, and the `/docs` fallback link.
- Trace tests assert that a failed refresh does not replace cached records.
- Responsive browser checks cover 1440x900 and approximately 390x844 with no page-level horizontal overflow or covered primary controls.
- Client tests assert bearer injection, renewal replacement, decoded
  `auth_unauthorized` clearing, `admin_unauthorized` preservation, and that
  stale renewal/401 responses cannot mutate a replacement account session.
  App tests assert guest bootstrap, login/logout, username display, query-cache
  clearing, and account-keyed route remounting.

## 7. Wrong vs Correct

```tsx
// Wrong: every technical page becomes a primary tab.
const nav = [documents, retrieval, traces, reranker, operations, api]

// Correct: user and administrator workspaces have separate route sets.
const currentNav = pathname.startsWith("/admin") ? adminNav : normalNav
```

```tsx
// Wrong: IME confirmation submits, and a request value is shown as a result.
if (event.key === "Enter") event.currentTarget.form?.requestSubmit()
const effectiveRoutes = response.retrieval?.effective_routes ?? [
  request.retrievalMode,
]

// Correct: composition is not submission; absent diagnostics stay absent.
if (event.nativeEvent.isComposing) return
const effectiveRoutes = response.retrieval?.effective_routes
```

```ts
// Wrong: a feature owns a private authentication path.
fetch("/api/documents", { headers: { Authorization: token } })

// Correct: every feature uses the decoded client and shared transport.
api.documents()
```

```ts
// Wrong: any late response mutates whichever account is now stored.
if (newToken) replaceStoredToken(newToken)
if (response.status === 401) clearStoredSession()

// Correct: classify the error and compare with the request's captured token.
if (storedToken === requestToken && newToken) replaceStoredToken(newToken)
if (storedToken === requestToken && code === "auth_unauthorized") {
  clearStoredSession()
}
```

## Scenario: Vector-profile migration operations

### 1. Scope / Trigger

Use when changing the `/admin/operations` migration status, actions, polling,
or the backend vector-profile response schema.

### 2. Signatures

```ts
api.operations.vectorProfileStatus(adminToken)
api.operations.startVectorProfile(adminToken)
api.operations.commitVectorProfile(adminToken)
api.operations.rollbackVectorProfile(adminToken)
```

`vectorProfileMigrationSchema` is the only decoder for profile identities,
states, three-kind counts, gate flags, failure code, and nested reindex status.

### 3. Contracts

- The admin token stays in component state and only enters `X-Admin-Token`.
- Poll every second only for `MAINTENANCE`, `REBUILDING`, `VALIDATING`, and
  `ROLLING_BACK`; terminal states stop polling.
- Start requires a visible confirmation checkbox. Commit requires
  `ready_to_commit` plus a separate evaluation acknowledgement. Successful
  actions reset their confirmation state and refetch durable status.
- Failed migration offers rollback, not restart. Long immutable identities use
  ellipsis and title text; Chunk/Entity/Relation show actual and baseline counts.
- Migration actions share the existing Operations error region and never infer
  success locally from the requested action.

### 4. Validation & Error Matrix

| Condition | Required UI behavior |
| --- | --- |
| unauthorized status/action | decoded safe error; bearer session remains |
| `NOT_STARTED`/`ROLLED_BACK` without start confirmation | start disabled |
| `READY` without evaluation acknowledgement | commit disabled |
| failed migration | safe failure code visible; start disabled; rollback available |
| action pending | all conflicting migration/reindex commands disabled |
| long identity or 390px viewport | no page overflow; controls stay inside panel |

### 5. Good / Base / Bad Cases

- Good: READY with matching counts enables commit only after evaluation consent,
  then refetches COMMITTED state.
- Base: locked page shows no migration payload until explicit admin authorization.
- Bad: store admin token, send it in a URL/query key, enable restart from FAILED,
  or let long identity text expand the page width.

### 6. Tests Required

- Client tests assert Zod decoding, header-only token, and exact confirmation JSON.
- Component tests cover authorization, status rendering, checkbox gating, action
  refetch, and accessible names.
- Browser checks at 1440x900 and 390x844 assert zero horizontal overflow, all
  migration buttons inside the panel, long identity truncation, and no console errors.

### 7. Wrong vs Correct

```tsx
// Wrong: optimistic local cutover and persisted administrator secret.
localStorage.setItem("admin-token", token)
setState("COMMITTED")

// Correct: explicit consent followed by a decoded durable-status refetch.
await api.operations.commitVectorProfile(adminToken)
setEvaluationAcknowledged(false)
await vectorProfile.refetch()
```
