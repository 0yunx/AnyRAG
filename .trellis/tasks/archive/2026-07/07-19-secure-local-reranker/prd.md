# Secure Local Reranker Management

## Goal

Allow administrators to install the allowlisted local BAAI reranker safely without query-time
downloads.

## Requirements

- Require feature switch, admin token, and explicit confirmation.
- Allow only `BAAI/bge-reranker-v2-m3` at a fixed revision.
- Download to a temporary directory, verify manifest and hashes, then publish atomically.
- Cancellation or corruption cannot replace an existing install.

## Acceptance Criteria

- Unauthorized, wrong-repository, mutable-revision, and hash-mismatch requests fail closed.
- Successful installs load with `local_files_only=True`.
- Failed or cancelled installs preserve the previous directory.
- Normal queries contain no download path.
