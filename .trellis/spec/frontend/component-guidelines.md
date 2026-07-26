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

## Scenario: Multi-format document state and diagnostics

### 1. Scope / Trigger

Use when changing the document table, upload control, or detail dialog for
Markdown/PDF/CSV state.

### 2. Signatures

```ts
api.upload(file: File)
DocumentSummary = { media_type; has_warnings; ... }
DocumentDetail = { diagnostics; chunks: Array<{ spans; ... }>; ... }
```

### 3. Contracts

- `schemas.ts` decodes media type, warnings, diagnostics and page/row spans.
- The client maps `.md/.pdf/.csv` to canonical media types and rejects other
  extensions before fetch.
- The existing table shows a compact format marker and warning status without
  adding a route or client-side parser. Detail shows diagnostics before chunks.
- TanStack Query remains the only remote-state owner.

### 4. Validation & Error Matrix

| Condition | UI behavior |
| --- | --- |
| unsupported local extension | safe pre-request error; no fetch |
| `has_warnings=true` | visible accessible warning icon in the row |
| detail diagnostics present | ordered warning region with page/row location |
| diagnostics/spans absent from older response | decoder defaults to empty arrays |

### 5. Good / Base / Bad Cases

- Good: one PDF row shows its format and warning, and the detail ties warning
  page 2 to chunk provenance page 1.
- Base: Markdown without warnings looks and behaves as before.
- Bad: infer warnings from filename, parse PDF/CSV in React, or duplicate API
  payload casts in the component.

### 6. Tests Required

- Zod/client tests assert all three Content-Types and pre-request rejection.
- Testing Library asserts format, warning, diagnostics order and provenance.
- Browser checks at 1440x900 and approximately 390x844 assert no page overflow,
  coherent modal centering and a visible pinned destructive action.

### 7. Wrong vs Correct

Wrong: send every file as `text/markdown` and cast warnings inside
`DocumentPage`.

Correct: map the allowlisted extension in `client.ts`, decode once in
`schemas.ts`, and render the inferred DTO.
