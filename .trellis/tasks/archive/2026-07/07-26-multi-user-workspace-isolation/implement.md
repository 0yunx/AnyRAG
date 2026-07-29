# Multi-user workspace isolation implementation plan

## 1. Authentication core and configuration

- [x] Add explicit JWT and bcrypt runtime dependencies.
- [x] Add typed auth settings to the single composition boundary and document
  `AUTH_ACCOUNTS`, `TOKEN_SECRET`, `AUTH_DEFAULT_ACCOUNT`, and
  `WHITELIST_PATHS` in `.env.example` and the configuration contract.
- [x] Implement account parsing, password verification, JWT issue/validate,
  renewal-window detection, whitelist matching, and opaque workspace mapping in
  `src/backend/auth.py`.
- [x] Add focused unit tests for plaintext/bcrypt accounts, malformed config,
  duplicate usernames, default-account validation, token claims/expiry/renewal,
  unknown users, guest mode, and whitelist boundaries.

## 2. Workspace-bound runtime registry

- [x] Allow composition factories to receive one already validated
  `AppSettings` with a workspace override instead of rereading `.env`.
- [x] Extract the current lifespan-built service graph into an independently
  closable workspace runtime.
- [x] Build one runtime per configured workspace at startup and one base runtime
  in guest mode; namespace invocation logs consistently with document files.
- [x] Resolve `AppServices` from the authenticated request workspace with no
  fallback or mutable global current-workspace state.
- [x] Preserve injected-service test construction and verify all runtimes close
  on normal and failed startup/shutdown paths.

## 3. FastAPI authentication flow

- [x] Add typed `/auth/config` and `/login` contracts.
- [x] Add authentication middleware for protected routes, safe 401 envelopes,
  request principal/workspace state, and `X-New-Token` renewal.
- [x] Require bearer authentication in addition to the existing
  `X-Admin-Token` checks on operational routes.
- [x] Add API tests for login failures, guest mode, public/protected paths,
  renewal, default-account mapping, and two-user service selection.
- [x] Add a cross-account route matrix covering document list/detail/upload/
  delete/index, retrieval/chat, traces, recovery/GC/reindex, and attempts to use
  forged workspace headers.

## 4. Browser login and session handling

- [x] Add auth schemas and a single client request wrapper that injects bearer
  tokens, stores `X-New-Token`, and reports protected 401 state.
- [x] Add the login page and app-level auth gate for enabled and guest modes.
- [x] Show username/logout in the shell while keeping admin-token state local to
  its existing feature components.
- [x] Clear TanStack Query state and remount feature-local state on login,
  logout, or account change.
- [x] Add frontend tests for login errors/success, guest bootstrap, header
  injection, token renewal, 401 logout, account-state clearing, and accessible
  keyboard/mobile behavior.

## 5. Validation and review gates

- [x] Run backend formatting/lint: `uv run ruff check src tests`.
- [x] Run backend type checking: `uv run mypy`.
- [x] Run focused auth/API/isolation tests, then `uv run pytest`.
- [x] Run frontend `pnpm format:check`, `pnpm lint`, `pnpm typecheck`,
  `pnpm test -- --run`, and `pnpm build` from `src/frontend`.
- [x] Start the local application and verify desktop 1440x900 plus mobile
  390x844 login, logout, navigation, token expiry handling, and account data
  separation with browser screenshots.
- [x] Re-read the PRD acceptance criteria, inspect the final diff for secrets or
  unrelated changes, and record any remaining localStorage/JWT limitations.

## Risk and rollback points

- Keep the no-auth guest path working after each backend step; it is the direct
  rollback behavior for existing local users and tests.
- Do not change SQL schemas or vector collection identities. A request that
  cannot resolve a workspace must fail closed rather than use the base runtime.
- Preserve `ADMIN_API_TOKEN` checks exactly; bearer authentication is additive.
- If runtime extraction destabilizes startup, revert only the registry wiring
  while retaining the independently tested auth module and frontend gate.
