# Frontend Development Guidelines

## Current status

The frontend is intentionally deferred. There is no src/frontend app, UI framework, state library, styling system, or TypeScript configuration. Do not add frontend code as part of the backend MVP without a separate task selecting those choices and defining API integration.

These pages state only the established boundary conditions; revise them with real source/test references when the first frontend ships.

| Guide | Current use |
| --- | --- |
| [Directory structure](./directory-structure.md) | Reserved boundary |
| [Components](./component-guidelines.md) | Framework deferred |
| [Hooks](./hook-guidelines.md) | Framework deferred |
| [State](./state-management.md) | Server-state boundary |
| [Type safety](./type-safety.md) | HTTP contract |
| [Quality](./quality-guidelines.md) | First frontend task requirements |

## Pre-Development Checklist

- Create a frontend task and select framework, build tool, style system, state/data-fetching library, and test runner.
- Define FastAPI request/response schemas before building screens.
- Replace all deferred guidance with real implementation and test paths.

## Quality Check

No frontend commands exist. The first frontend task must add and document formatting, linting, type checks, tests, and accessibility checks.
