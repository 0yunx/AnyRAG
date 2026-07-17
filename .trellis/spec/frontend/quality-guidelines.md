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
