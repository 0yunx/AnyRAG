# Frontend Quality Guidelines

Run from `src/frontend`:

```powershell
pnpm install --frozen-lockfile
pnpm format:check
pnpm lint
pnpm typecheck
pnpm test --run
pnpm build
```

Tests must cover API decoding/error envelopes and changed user workflows. UI checks verify desktop/mobile layout, keyboard focus, reduced motion, loading/empty/error states, and axe results. The app is local-only: Vite binds `127.0.0.1`, proxies `/api`, and no client code contains credentials or absolute local paths.

For responsive table actions, test a populated row rather than only the empty
state. At desktop and a narrow mobile viewport, assert the action button's
bounding box stays inside the scroll panel and inspect a screenshot for clipped
icons, labels, or adjacent columns.
