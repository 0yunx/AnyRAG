"""Safe source-file loading producing immutable ``SourceFile`` snapshots.

This module splits safe path resolution and bounded byte reading away from
format parsing. It uses one explicit policy table for Markdown, PDF, and CSV.
The loader does not assign a logical document identity; that is the Parser's
responsibility.

The 2 MiB cap is enforced both at upload and here because maintenance reindex
may encounter files placed in the document root outside the upload API.
``workspace_id`` reuses the shared ``DEFAULT_WORKSPACE_ID`` scope so source
identity is stable across the graph and ingestion layers.
"""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path, PurePosixPath

from backend.core.documents import SourceFile
from backend.core.graph import DEFAULT_WORKSPACE_ID
from backend.loaders import markdown_source
from backend.loaders.document_source import (
    MARKDOWN_POLICY,
    TXT_POLICY,
    DocumentReadError,
    policy_for_file_name,
    resolve_document_path,
    validate_source_content,
)

MARKDOWN_MEDIA_TYPE = MARKDOWN_POLICY.media_type


def _normalize_relative_path(file_name: str) -> str:
    """Normalize one validated single-segment filename to a POSIX path.

    ``validate_markdown_name`` already rejects separators, absolute paths and
    drive letters, so the input is one safe segment. Normalization keeps the
    public contract explicit and future-proof against multi-segment sources.
    """
    return PurePosixPath(file_name).as_posix()


def derive_source_id(*, workspace_id: str, relative_path: str) -> str:
    """Stable digest of workspace plus normalized locator, independent of content."""
    payload = f"{workspace_id}\0{relative_path}".encode("utf-8")
    return sha256(payload).hexdigest()


def derive_document_id(*, workspace_id: str, file_name: str) -> str:
    """Preserve the document-library identity while scoping non-default workspaces."""
    seed = file_name if workspace_id == DEFAULT_WORKSPACE_ID else f"{workspace_id}\0{file_name}"
    return sha256(seed.encode("utf-8")).hexdigest()


def source_file_from_content(
    *,
    file_name: str,
    content: bytes,
    workspace_id: str = DEFAULT_WORKSPACE_ID,
) -> SourceFile:
    """Validate source bytes and build the canonical immutable snapshot."""
    policy = policy_for_file_name(file_name)
    validate_source_content(policy=policy, content=content)

    normalized_content = content
    if policy in (MARKDOWN_POLICY, TXT_POLICY):
        text = content.decode("utf-8")
        normalized_content = text.replace("\r\n", "\n").replace("\r", "\n").encode("utf-8")

    relative_path = _normalize_relative_path(file_name)
    content_hash = sha256(normalized_content).hexdigest()
    return SourceFile(
        workspace_id=workspace_id,
        source_id=derive_source_id(
            workspace_id=workspace_id, relative_path=relative_path
        ),
        file_name=file_name,
        relative_path=relative_path,
        media_type=policy.media_type,
        content=normalized_content,
        content_hash=content_hash,
        source_version=content_hash,
    )


def load_source_file(
    *,
    file_name: str,
    workspace_id: str = DEFAULT_WORKSPACE_ID,
    root: Path | None = None,
) -> SourceFile:
    """Read bounded source bytes once and return an immutable ``SourceFile``."""
    policy = policy_for_file_name(file_name)
    path = resolve_document_path(
        file_name=file_name,
        root=root or markdown_source.MVP_DOCUMENT_DIRECTORY,
    )
    try:
        with path.open("rb") as source:
            raw_bytes = source.read(policy.max_bytes + 1)
    except OSError as error:
        raise DocumentReadError("The document could not be read.") from error

    # The loader does not parse Markdown, but it must (1) preserve the existing
    # invalid-UTF-8 error mapping at load time and (2) keep content_hash and
    # character offsets byte-for-byte identical to the legacy ``read_text``
    # pipeline, which applied Python universal-newline translation (CRLF and
    # lone CR -> LF). Without this normalization, CRLF-uploaded sources would
    # hash differently from the stored legacy content_hash and break the
    # "same raw hash -> unchanged" identity check, and offsets would drift from
    # the golden baseline. Future binary formats opt out via media-type policy.
    return source_file_from_content(
        file_name=file_name,
        content=raw_bytes,
        workspace_id=workspace_id,
    )


class SourceFileLoader:
    """Read one supported source file as an immutable ``SourceFile``.

    Production composition injects this loader into ``IngestionService`` so
    the service can resolve a source by name without coupling to the filesystem
    inside the parse/chunk path. It is a thin wrapper over
    :func:`load_source_file` to keep the boundary explicit and testable.
    """

    def __init__(
        self,
        *,
        workspace_id: str = DEFAULT_WORKSPACE_ID,
        root: Path | None = None,
    ) -> None:
        self._workspace_id = workspace_id
        self._root = root

    def load(self, file_name: str) -> SourceFile:
        return load_source_file(
            file_name=file_name,
            workspace_id=self._workspace_id,
            root=self._root,
        )

