# Frontend Development Guidelines

## Current status

The local debug console is a React 19 + Vite 8 + Tailwind CSS v4 TypeScript application in `src/frontend`. React Router owns navigation, TanStack Query owns server state, and Zod validates the FastAPI boundary.

| Guide | Current use |
| --- | --- |
| [Directory structure](./directory-structure.md) | Feature-first React layout |
| [Components](./component-guidelines.md) | Semantic operational UI |
| [Hooks](./hook-guidelines.md) | Query and local-state boundaries |
| [State](./state-management.md) | URL/local/server ownership |
| [Type safety](./type-safety.md) | Zod HTTP boundary |
| [Quality](./quality-guidelines.md) | Reproducible commands |

## Pre-Development Checklist

- Read API schemas before changing a feature payload.
- Keep remote state in TanStack Query and interaction state local.
- Run the frontend quality commands before review.

## Quality Check

Run the commands in `quality-guidelines.md` and inspect desktop/mobile layouts for overlap.
