# Design

Add an async document metadata port implemented with `AsyncSession`; retain synchronous access
only behind an explicit compatibility adapter. Use workspace-aware composite uniqueness for
document/source identity, backfill existing rows to `default`, and audit joins on both sides.
