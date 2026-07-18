# Bug Analysis: Existing delete action was not discoverable

## 1. Root Cause Category

- **Category**: D/E - Test coverage gap and implicit UI assumption
- **Specific cause**: Deletion existed across frontend, API, and storage, but
  the UI relied on an icon-only command and tests never rendered a populated
  document row at a narrow viewport. The fixed mobile table allocated too
  little space for the action column and clipped the label.

## 2. Why The First Layout Fix Was Incomplete

1. Adding visible text solved semantic discoverability but increased the action
   width without changing mobile column allocation.
2. A sticky cell did not solve a fixed-layout table whose action cell itself
   was narrower than its contents.
3. Measuring the real 390px viewport revealed the overflow; hiding secondary
   columns and assigning explicit widths removed it.

## 3. Prevention Mechanisms

| Priority | Mechanism | Specific Action | Status |
| --- | --- | --- | --- |
| P0 | UI contract | Use icon plus `删除`, accessible name, and row pending state. | Done |
| P0 | Responsive layout | Reserve the mobile action column and hide secondary columns first. | Done |
| P0 | Test coverage | Cover confirm, cancel, pending, success, and failure interactions. | Done |
| P0 | Backend coverage | Assert 204 delegation and file/vector/metadata removal. | Done |
| P1 | Visual QA | Measure and inspect populated rows at desktop and 390px widths. | Done |

## 4. Systematic Expansion

- Other icon-only destructive controls should be checked for discoverability,
  especially inside fixed-layout or horizontally scrollable tables.
- Empty-state screenshots cannot validate row controls; representative data is
  required during visual QA.

## 5. Knowledge Capture

- [x] Updated frontend component and quality specifications.
- [x] Updated backend API deletion test requirements.
- [x] Added frontend interaction and backend workflow/route tests.
- [x] Confirmed there is no `src/templates/markdown/spec` tree to synchronize.
