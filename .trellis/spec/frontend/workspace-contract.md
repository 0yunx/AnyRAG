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
| Invalid administrator token | Render the decoded backend error; do not persist or share the token |

## 5. Good / Base / Bad Cases

- Good: a successful ask renders the real answer, sources, and an optional expandable diagnostics section.
- Base: an empty retrieval page shows the composer plus a disabled history control describing the missing SQL history backend.
- Bad: storing turns in `localStorage`, exposing all administrator tools as primary tabs, or inventing a graph page without an API.

## 6. Tests Required

- Shell tests assert the exact normal/admin navigation sets, administrator round trip, legacy redirects, theme persistence, and no Knowledge Graph entry.
- Retrieval tests assert captured RAG/Agent settings, IME-safe Enter handling,
  success, inline failure/retry, response-backed diagnostics, disabled history,
  and in-memory clearing.
- API docs tests assert OpenAPI availability probing, iframe theme updates,
  early load handling, load failure retry, and the `/docs` fallback link.
- Trace tests assert that a failed refresh does not replace cached records.
- Responsive browser checks cover 1440x900 and approximately 390x844 with no page-level horizontal overflow or covered primary controls.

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
