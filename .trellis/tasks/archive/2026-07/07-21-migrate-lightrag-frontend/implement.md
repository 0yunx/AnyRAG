# LightRAG-style AnyRAG Frontend Implementation Plan

> **For agentic workers:** Execute this plan task-by-task in the primary Codex session. Each task uses a test-first red/green cycle and receives a review checkpoint before moving on.

**Goal:** Rebuild AnyRAG's existing React frontend around a faithful LightRAG-style workspace, with Documents, Retrieval, and API as normal tabs and Traces, Reranker, and Operations behind one green Administrator entry.

**Architecture:** A single router-aware `AppShell` owns the 40px header, theme, normal/admin navigation, and full-height content frame. Feature pages keep using the existing decoded AnyRAG API client and TanStack Query; page-specific interaction state stays local. No backend contract, framework, package manager, or LightRAG state/UI dependency is introduced.

**Tech Stack:** React 19, React Router 7, TanStack Query 5, Zod 4, Tailwind CSS v4/CSS, Vitest, Testing Library, jest-axe, Vite 8.

## Global Constraints

- Treat `D:\Program Files\test\LightRAG\lightrag_webui` as a read-only visual and interaction reference.
- Keep AnyRAG on its existing React/Vite/pnpm stack; Bun is not a migration target.
- Do not modify backend APIs or database structures.
- Do not add a Knowledge Graph tab, route, placeholder, or mock data in this iteration.
- Do not persist retrieval messages or administrator tokens in browser storage.
- Preserve the current uncommitted `/api/rag/retrieve` client/schema tests, theme/iframe synchronization, explicit Testing Library cleanup, and narrowed Vite `/api/` proxy.
- Do not bulk-delete files or directories; only remove one explicitly named file if deletion becomes necessary.

---

### Task 1: Shared LightRAG-style shell and workspace routing

**Files:**

- Modify: `src/frontend/src/app/App.test.tsx`
- Modify: `src/frontend/src/app/App.tsx`
- Modify: `src/frontend/src/styles/index.css`

**Interfaces:**

- Produces `AppTheme = "light" | "dark"` through `<Outlet context={{ theme }}>` for `ApiDocsPage`.
- Produces normal routes `/documents`, `/retrieval`, `/api` and administrator routes `/admin/traces`, `/admin/reranker`, `/admin/operations`.
- Compatibility routes `/query` and `/api-docs` redirect to `/retrieval` and `/api` respectively.
- `AppShell` remembers the last normal route in component memory and uses the green `管理员` control to enter/leave administrator mode.

- [x] **Step 1: Replace shell tests with the approved navigation contract**

Add tests that start at `/documents` and assert:

```tsx
expect(screen.getByRole("banner")).toHaveClass("site-header")
expect(screen.getByRole("navigation", { name: "主工作区" })).toBeVisible()
expect(screen.getByRole("link", { name: "文档" })).toBeVisible()
expect(screen.getByRole("link", { name: "检索" })).toBeVisible()
expect(screen.getByRole("link", { name: "API" })).toBeVisible()
expect(screen.queryByText("知识图谱")).not.toBeInTheDocument()
expect(screen.queryByRole("link", { name: "调用记录" })).not.toBeInTheDocument()
```

Add an administrator toggle test:

```tsx
await user.click(screen.getByRole("button", { name: "进入管理员工作区" }))
expect(screen.getByRole("navigation", { name: "管理员工作区" })).toBeVisible()
expect(screen.getByRole("link", { name: "调用记录" })).toBeVisible()
expect(screen.getByRole("link", { name: "本地排序器" })).toBeVisible()
expect(screen.getByRole("link", { name: "运行维护" })).toBeVisible()
expect(screen.getByRole("button", { name: "返回普通工作区" })).toHaveAttribute(
  "aria-pressed",
  "true",
)
```

Retain the theme persistence/iframe assertion, updating the API route and link names to `/api` and `API`.

- [x] **Step 2: Run the shell tests and verify the old seven-tab shell fails**

Run from `src/frontend`:

```powershell
pnpm test --run src/app/App.test.tsx
```

Expected: failures for missing `主工作区`, missing administrator button, wrong default route, and old admin links exposed in primary navigation.

- [x] **Step 3: Implement a data-driven shared shell**

In `App.tsx`, define focused navigation records:

```tsx
const normalNav = [
  { to: "/documents", label: "文档", icon: Database },
  { to: "/retrieval", label: "检索", icon: Search },
  { to: "/api", label: "API", icon: BookOpen },
] as const

const adminNav = [
  { to: "/admin/traces", label: "调用记录", icon: Activity },
  { to: "/admin/reranker", label: "本地排序器", icon: ShieldCheck },
  { to: "/admin/operations", label: "运行维护", icon: Wrench },
] as const
```

Use `useLocation`/`useNavigate` inside `AppShell` to select `adminNav` when the path starts with `/admin/`, record normal route changes in a ref, enter at `/admin/traces`, and return to the ref value. Render a compact brand, centered current navigation, theme icon button, and emerald administrator button. Configure index and wildcard routes so unsupported paths resolve to `/documents`; do not register any graph route.

- [x] **Step 4: Replace shell sizing and navigation CSS**

Make `.app-frame` exactly `100dvh` with overflow hidden, `.site-header` a three-column 40px grid, `.top-nav-link` 28px high, and `.workspace` `min-height: 0; height: calc(100dvh - 40px)`. Use neutral semantic variables and emerald active states. Remove the 58px branded-card rules and prevent page-level hero spacing from affecting new full-height pages.

- [x] **Step 5: Run shell tests and accessibility audit**

Run:

```powershell
pnpm test --run src/app/App.test.tsx
```

Expected: all shell tests pass, including `axe(container).violations === []`.

---

### Task 2: LightRAG-style full-height Documents workspace

**Files:**

- Modify: `src/frontend/src/features/documents/DocumentPage.test.tsx`
- Modify: `src/frontend/src/features/documents/DocumentPage.tsx`
- Modify: `src/frontend/src/styles/index.css`

**Interfaces:**

- Consumes unchanged `api.documents()`, `api.document(id)`, `api.upload(file)`, `api.index(id)`, and `api.delete(id)` methods.
- Produces an on-demand document detail dialog named `文档详情` while preserving row-scoped index/delete operations.
- Status filtering is client-side over the already decoded document list; it does not invent server pagination or status transitions.

- [x] **Step 1: Add tests for the single-panel layout and on-demand detail**

Extend `DocumentPage.test.tsx` with a populated document and assert:

```tsx
expect(await screen.findByRole("region", { name: "文档管理" })).toBeVisible()
expect(screen.getByRole("button", { name: "全部 1" })).toHaveAttribute(
  "aria-pressed",
  "true",
)
expect(screen.queryByRole("dialog")).not.toBeInTheDocument()
await user.click(screen.getByRole("button", { name: "查看 guide.md 详情" }))
expect(await screen.findByRole("dialog", { name: "文档详情" })).toBeVisible()
expect(screen.getByText("Chunk 1")).toBeVisible()
```

Update existing deletion assertions to interact with the new row structure, and add explicit loading/error/empty assertions within the `文档管理` region.

- [x] **Step 2: Run the document tests and verify the permanent split view fails**

Run:

```powershell
pnpm test --run src/features/documents/DocumentPage.test.tsx
```

Expected: failure because details are permanently rendered in an aside, the toolbar/filter buttons do not exist, and the page lacks the named full-height region.

- [x] **Step 3: Implement the compact document panel**

Refactor `DocumentPage` to render:

```tsx
<section className="document-workspace" aria-label="文档管理">
  <header className="document-toolbar">...</header>
  <div className="document-card">
    <div className="document-card-header">...</div>
    <div className="document-table-scroll">...</div>
  </div>
  {selected ? <DocumentDetailDialog ... /> : null}
</section>
```

Keep upload, refresh, index, delete, loading/error/empty behavior. Provide `全部`, `已索引`, `未索引`, and `失败` filters derived from `status`/`error_code`; display counts in each accessible name. Use a native `<dialog open>`-style accessible wrapper or `role="dialog" aria-modal="true"` with close button, Escape handling, and a viewport-bounded scroll area. Request detail only after opening it.

- [x] **Step 4: Implement LightRAG-density document CSS**

Use 8–12px panel spacing, a bordered table container, sticky 36–40px header, and stable row action column. On narrow screens hide chunk count and timestamp before allowing the visible `删除` action to clip. Ensure dialog max dimensions remain within `calc(100vw - 24px)` and `calc(100dvh - 80px)`.

- [x] **Step 5: Run document tests**

Run:

```powershell
pnpm test --run src/features/documents/DocumentPage.test.tsx
```

Expected: all document loading, error, empty, detail, index, and delete tests pass.

---

### Task 3: User-facing Retrieval conversation workspace

**Files:**

- Replace behavior in: `src/frontend/src/features/retrieval/RetrievalPage.test.tsx`
- Replace behavior in: `src/frontend/src/features/retrieval/RetrievalPage.tsx`
- Modify: `src/frontend/src/styles/index.css`
- Retain without behavioral changes: `src/frontend/src/api/client.ts`
- Retain without behavioral changes: `src/frontend/src/api/schemas.ts`

**Interfaces:**

- Consumes `api.ask(mode, question, similarityTopK, retrievalMode)` and optionally `api.trace(requestId)` for real phase timing.
- Retains `api.retrieve(...)` and `ragRetrieveResponseSchema` as decoded internal capability, but the UI no longer exposes a retrieval-analysis route/page.
- Owns `ConversationTurn[]` in component memory only:

```ts
type ConversationTurn = {
  id: string
  question: string
  request: { mode: "rag" | "agent"; retrievalMode: RetrievalMode; topK: number }
  state: "pending" | "success" | "error"
  response?: Awaited<ReturnType<typeof api.ask>>
  error?: string
}
```

- [x] **Step 1: Replace retrieval-analysis tests with conversation tests**

Add tests that assert the initial LightRAG-like surface:

```tsx
expect(screen.getByText("请输入查询内容开始检索")).toBeVisible()
expect(screen.getByRole("button", { name: "历史记录" })).toBeDisabled()
expect(screen.getByRole("button", { name: "历史记录" })).toHaveDescription(
  "后端 SQL 对话记录尚未接入",
)
expect(screen.getByRole("button", { name: "发送" })).toBeDisabled()
```

Mock `api.ask` and verify RAG/Agent, retrieval mode, and Top K values. On success assert question, answer, source, and collapsed `查看诊断` control. On failure assert the original question remains beside an inline error and `重试` button; clicking retry calls `api.ask` with the captured request settings. Verify `清空当前对话` removes in-memory turns without writing retrieval history to `localStorage`.

- [x] **Step 2: Run retrieval tests and verify the analysis workbench fails**

Run:

```powershell
pnpm test --run src/features/retrieval/RetrievalPage.test.tsx
```

Expected: failures because the existing page calls `api.retrieve`, renders analysis cards, and has no message/error retry/history placeholder model.

- [x] **Step 3: Implement in-memory independent question turns**

Use a `useState<ConversationTurn[]>` list and a mutation whose variables contain the turn id plus captured request settings. Add the pending turn before calling `api.ask`; update only that turn on success/error. `重试` changes the same turn back to pending and reuses its stored settings. Do not send prior turns to the API and do not add any storage effect.

Render a scrollable `.retrieval-chat` with question bubbles and response panels, an empty state, and a fixed `.retrieval-input-bar` containing clear, disabled history, textarea, and send. Keep a compact `.retrieval-settings` aside with RAG/Agent, direct/entity/relation/mix, and Top K.

- [x] **Step 4: Add real diagnostics without creating another page**

Inside a successful response render `<details>` named `查看诊断`. Include only available fields: request id, requested/effective retrieval routes, reranker status, degradation reasons, and source route scores. If a request id exists, use the existing `api.trace` query policy in a turn-local diagnostic component to show real stage timings after expansion; do not invent missing metrics.

- [x] **Step 5: Implement Retrieval desktop/mobile CSS**

Desktop uses a full-height two-column layout with a flexible message/input column and a narrow settings panel. At <=820px, move settings into a collapsible block above the input, keep the composer visible, and ensure the bottom workspace navigation does not cover it. Use LightRAG-like restrained borders, neutral bubbles, and emerald send/active states.

- [x] **Step 6: Run retrieval and retained API client tests**

Run:

```powershell
pnpm test --run src/features/retrieval/RetrievalPage.test.tsx src/api/client.test.ts
```

Expected: conversation workflow and `/api/rag/retrieve` decode/request coverage both pass.

---

### Task 4: Compact API and Administrator workspaces

**Files:**

- Create: `src/frontend/src/features/api-docs/ApiDocsPage.test.tsx`
- Modify: `src/frontend/src/features/api-docs/ApiDocsPage.tsx`
- Create: `src/frontend/src/features/traces/TracePage.test.tsx`
- Modify: `src/frontend/src/features/traces/TracePage.tsx`
- Modify: `src/frontend/src/features/reranker/RerankerPage.tsx`
- Modify: `src/frontend/src/features/operations/OperationsPage.tsx`
- Modify: `src/frontend/src/features/reranker/RerankerPage.test.tsx`
- Modify: `src/frontend/src/features/operations/OperationsPage.test.tsx`
- Modify: `src/frontend/src/styles/index.css`

**Interfaces:**

- `ApiDocsPage` continues consuming `AppTheme` from `useOutletContext<{ theme: AppTheme }>()`.
- Administrator pages keep all existing API calls and token-locality contracts unchanged.
- All four pages produce continuous full-height panels without `.page-header` hero sections.

- [x] **Step 1: Add API iframe loading/fallback tests**

Test `/docs?theme=light`, theme updates, loading state, a synthetic iframe error, `重试 API 文档`, and an external fallback link:

```tsx
expect(screen.getByRole("link", { name: "在新窗口打开 API 文档" })).toHaveAttribute(
  "href",
  "/docs",
)
```

Use a retry key to assert the iframe is remounted after clicking retry.

- [x] **Step 2: Add administrator compact-layout regression tests**

For traces, mock `api.traces`/`api.trace` and verify the full-height list/detail panel plus explicit loading/empty/error states. Update reranker and operations tests to navigate through the green administrator entry or begin at `/admin/...`, while retaining assertions that tokens are passed only to their protected calls and changed tokens require reauthorization.

- [x] **Step 3: Run focused tests and verify page headers/fallback gaps fail**

Run:

```powershell
pnpm test --run src/features/api-docs src/features/traces src/features/reranker src/features/operations
```

Expected: API error fallback and compact panel assertions fail; existing admin behavior tests continue identifying any route-name changes needed.

- [x] **Step 4: Implement API iframe recovery**

Render a full-size `.api-workspace` with iframe loading overlay. On `onError`, replace it with an inline error state containing `重试 API 文档` and `<a href="/docs" target="_blank" rel="noreferrer">在新窗口打开 API 文档</a>`. Increment a local retry key and reset the error/loading state when retrying. Preserve theme URL synchronization.

- [x] **Step 5: Remove administrator hero wrappers while preserving behavior**

Refactor `TracePage`, `RerankerPage`, and `OperationsPage` outer markup to named `.admin-workspace-panel`/`.admin-panel-toolbar` containers. Keep existing queries, mutations, authorization attempt counters, consent semantics, polling, and safe error messages unchanged. Do not share or persist administrator tokens.

- [x] **Step 6: Apply compact administrator CSS and run focused tests**

Use 8–12px padding, continuous bordered panels, internal scroll regions, and neutral surfaces. Ensure operations panels collapse to one column on narrow screens and destructive/maintenance controls remain visible.

Run:

```powershell
pnpm test --run src/features/api-docs src/features/traces src/features/reranker src/features/operations
```

Expected: all API and administrator feature tests pass with no accessibility violations.

---

### Task 5: Full quality gate and visual parity review

**Files:**

- Modify as findings require: `src/frontend/src/styles/index.css`
- Modify as findings require: focused frontend tests only
- Update completion state: `.trellis/tasks/07-21-migrate-lightrag-frontend/implement.md`

**Interfaces:**

- Consumes the completed shell and feature pages.
- Produces automated quality evidence plus desktop/mobile screenshot evidence; no success claim is made without both or an explicit report that the browser capability is unavailable.

- [x] **Step 1: Run the complete frontend quality suite**

Run from `src/frontend`:

```powershell
pnpm format
pnpm format:check
pnpm lint
pnpm typecheck
pnpm test --run
pnpm build
```

Expected: every command exits 0. `pnpm format` is the only permitted bulk mechanical rewrite and must be reviewed with `git diff` afterward.

Evidence (2026-07-22): format check, lint, typecheck, Vitest (8 files / 34 tests), and the Vite production build all passed after restoring the shared shell router and conversation workflow tests. `pnpm format` left all 22 frontend files correctly formatted.

- [x] **Step 2: Run the retained backend retrieval contract tests**

Run from repository root:

```powershell
uv run pytest tests/backend/api/test_app.py -k "retrieve" -q
```

Expected: three retrieval API tests pass.

Evidence (2026-07-21): 3 passed, 18 deselected. The only output was the existing Starlette TestClient dependency deprecation warning.

- [x] **Step 3: Start or reuse both development servers**

Verify listening processes before starting duplicates. The reference remains read-only at `http://127.0.0.1:5175`; run AnyRAG on an available explicit port (prefer `5174` if free) with its backend on `8000`.

Evidence (2026-07-21): AnyRAG Vite on 5174 and the read-only LightRAG reference on 5175 return HTTP 200 at `/`; AnyRAG FastAPI on 8000 returns HTTP 200 at `/docs` when bypassing the host proxy. The repository-local tokenizer is absent, so the backend was started for this review with the official BAAI/bge-m3 `tokenizer.json` in the system temporary directory via `EMBEDDING_TOKENIZER_PATH`; no model asset or configuration was written to the repository. Chrome DevTools MCP later connected to the already-running AnyRAG and LightRAG tabs, so Steps 4–5 were completed without restarting either service.

- [x] **Step 4: Capture desktop reference comparisons**

At 1440×900 capture LightRAG and AnyRAG Documents, Retrieval, API, and light/dark header states. Inspect computed/visible behavior for:

- 40px header and 28px tabs;
- centered normal/admin nav and emerald selection;
- no Knowledge Graph label or route;
- content fills the remaining viewport;
- document actions are visible;
- retrieval composer/settings resemble the reference without fake streaming/history;
- API iframe fills its workspace.

Evidence (2026-07-22, Chrome DevTools MCP): compared both applications at an emulated 1440×900 viewport. AnyRAG uses a 40px header, 28px active tabs, centered normal/admin navigation, full-height workspaces, and zero page-level horizontal overflow. Documents, Retrieval, API, and all three administrator pages were inspected in AnyRAG; LightRAG Documents, Retrieval, and API were inspected as the read-only reference. The AnyRAG API iframe was checked in both light and dark modes, and no Knowledge Graph label or route is present. The dark theme remained active after navigating from `/api` to `/admin/traces`.

- [x] **Step 5: Capture narrow-screen checks**

At approximately 390×844 inspect both normal and administrator modes. Confirm the bottom current-workspace navigation remains inside the viewport, top-right controls do not overlap, retrieval input is not covered, document delete remains discoverable, dialogs fit, and no unexpected horizontal page overflow exists.

Evidence (2026-07-22, Chrome DevTools MCP): at 390×844, the shared bottom navigation occupies the final 66px without covering content; normal and administrator toolbars remain visible and do not overlap. The Retrieval composer ends 7px above the navigation after the Step 6 fix. A real temporary document was uploaded through the UI to verify the sticky action column and visible delete action; its detail dialog stayed within the viewport at 366×380px and closed with Escape. The temporary document was then deleted through the UI. Documents, Retrieval, API, Traces, Reranker, and Operations all had zero page-level horizontal overflow.

- [x] **Step 6: Fix only evidence-backed parity defects and rerun affected checks**

For each screenshot defect, change the smallest owning CSS/component and rerun its focused test plus the relevant screenshot. Do not add decorative features absent from the approved design.

Evidence (2026-07-22): visual review identified three scoped defects and each was fixed at its owner: same-origin Swagger received explicit dark-theme synchronization plus a regression test; the mobile document action column became sticky with a populated-row regression test; and `.retrieval-conversation-column` received `flex: 1`, moving the mobile composer to the bottom of the available workspace. Focused browser checks were repeated after each fix. The final full gate was rerun after the CSS fix: format, format check, lint, typecheck, 8 files / 32 tests, build, and 3 backend retrieval contract tests all passed.

- [x] **Step 7: Review the final diff and mark the plan complete**

Run:

```powershell
git diff --check
git status --short
git diff --stat
```

Expected: no whitespace errors; all modified files are within the approved frontend/task scope; no LightRAG source file changed; no Knowledge Graph or SQL history implementation was introduced.

Evidence (2026-07-22): `git diff --check` exited 0. The changed paths are limited to this task's AnyRAG frontend and Trellis spec/task files; no path under the LightRAG reference is modified. Source review confirms there is no graph tab/route and no conversation persistence implementation; the only retrieval-history text is the disabled SQL-backend placeholder. Theme persistence remains the approved `anyrag-theme` preference only.

Continuation verification (2026-07-24): reran the final full-scope gate after the IME composition, response-backed diagnostics, cached trace refresh, and early iframe lifecycle regressions were added. `pnpm format:check`, `pnpm lint`, `pnpm typecheck`, all 41 frontend tests, and the Vite production build passed. The retained backend retrieval contract suite passed with 3 tests (18 deselected), and `git diff --check` reported no whitespace errors. Source scans found no debug logging, type-safety suppressions, graph route, or retrieval-history persistence.
