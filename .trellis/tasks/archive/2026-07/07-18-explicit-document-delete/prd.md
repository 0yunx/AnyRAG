# Make document deletion explicit

## Goal

Make Markdown document deletion easy to discover and safe to operate from the
document management page, while proving that the existing backend contract
removes the source file, vector data, and metadata together.

## Background

- `DocumentPage.tsx` currently exposes deletion only as an icon in the final
  table column, so users can reasonably miss the operation.
- The frontend client and FastAPI already use
  `DELETE /api/documents/{document_id}`.
- `DocumentLibrary.delete()` already coordinates vector, metadata, and source
  file deletion, but the route and workflow lack direct regression coverage.

## Requirements

- Show a visible icon-and-text delete command for every document row.
- Keep the existing confirmation prompt explaining that the document and its
  index will be removed.
- While a deletion is pending, disable the affected row's destructive action
  and show a clear pending label; other rows remain readable.
- On success, refresh the document collection and clear cached/selected detail
  only when it belongs to the deleted document.
- On failure, retain the current list/detail state and show the existing error
  notice.
- Preserve the existing HTTP contract: successful deletion returns 204 from
  `DELETE /api/documents/{document_id}`.
- Add focused frontend interaction coverage plus backend route/workflow
  regression coverage without making external provider calls.

## Acceptance Criteria

- [x] Every document row visibly displays a red `删除` command with a trash
      icon and accessible name.
- [x] Cancelling confirmation sends no DELETE request.
- [x] Confirming deletion sends one request for the correct document ID and
      prevents duplicate submission while it is pending.
- [x] Successful deletion refreshes the collection and does not leave deleted
      detail selected or cached.
- [x] Failed deletion displays an error without removing the row locally.
- [x] The backend route returns 204 and delegates the requested ID once.
- [x] The workflow deletes the vector entry, SQLite metadata, and one explicit
      Markdown source file.
- [x] Frontend tests, type checks, lint, build, and relevant backend checks pass.

## Out Of Scope

- Bulk deletion, undo/recycle-bin behavior, and automatic retry.
- Changing document identifiers, upload/index behavior, or HTTP paths.
- Deleting directories or more than the one source file resolved by the
  validated document ID.
