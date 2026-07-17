# Frontend Component Guidelines

React 19 components use TypeScript and Tailwind CSS v4. Pages live under `src/frontend/src/features/<feature>` and consume only decoded API values from `src/frontend/src/api`.

- Use semantic HTML, visible focus, stable control dimensions, and lucide-react icons.
- Keep server loading/error/empty state explicit; never render Mock success data.
- Keep local form/selection state in the owning component. Do not create global state for it.
- Use cards only for repeated records or framed inspectors; page structure uses continuous panels and dividers.
- Tests use Testing Library by role/name and axe for accessibility.

```tsx
// Correct: a page receives a decoded DTO through the API client.
const documents = useQuery({ queryKey: ["documents"], queryFn: api.documents })

// Wrong: a component reads SQLite/Chroma-shaped raw fields or casts JSON.
const rows = (await response.json()) as DatabaseDocument[]
```
