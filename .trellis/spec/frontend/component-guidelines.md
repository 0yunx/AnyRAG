# Frontend Component Guidelines

React 19 components use TypeScript and Tailwind CSS v4. Pages live under `src/frontend/src/features/<feature>` and consume only decoded API values from `src/frontend/src/api`.

- Use semantic HTML, visible focus, stable control dimensions, and lucide-react icons.
- Destructive row actions must remain discoverable at every supported width.
  Use an icon plus a direct verb such as `删除` when an icon-only action has
  proven ambiguous, disable only the pending row, and reserve a stable action
  column. On narrow tables, hide lower-priority data columns before allowing
  the destructive action to overflow or require horizontal discovery.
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

```tsx
// Correct: stable accessible name, visible command, and row-scoped pending state.
<button
  aria-label={`删除 ${document.file_name}`}
  disabled={deletingId === document.document_id}
>
  <Trash2 aria-hidden="true" />
  <span>{deletingId === document.document_id ? "删除中" : "删除"}</span>
</button>
```
