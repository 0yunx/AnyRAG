# Frontend State Management

| State kind | Owner |
| --- | --- |
| Documents, traces, answers | FastAPI + TanStack Query |
| Current page | React Router |
| Selected row, form values, panel mode | Local React state |

Do not copy retrieval, indexing, trace aggregation, or document status transitions into browser state. After uploads/index/delete, invalidate server data and render the returned state instead of guessing success locally.
