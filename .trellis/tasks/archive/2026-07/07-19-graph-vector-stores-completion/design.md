# Parent Design

SQL owns visibility, text, leases, generations, pointers, jobs, and health state. Chroma stays
a rebuildable derived index. Persistence is foundational; GC and operations follow it; LLM
reliability and model management are independent; verification runs last.

Each child preserves project contracts, additive APIs, bounded cancellable workers, and
rollback-safe migrations. Failures leave prior active data intact.
