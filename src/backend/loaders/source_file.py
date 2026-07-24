"""Safe source-file loading producing immutable ``SourceFile`` snapshots.

This module splits safe path resolution and bounded byte reading away from
Markdown decoding. It reuses the existing path-safety machinery from
``markdown_source`` so unsafe-name, missing-file, invalid-UTF-8 and read
error mappings stay byte-for-byte identical to the MVP loader. The loader
does not decode Markdown into text and does not assign a logical document
identity; those are the Parser's responsibilities.

The 2 MiB upload cap is enforced at the document-library upload boundary
(``DocumentSizeError``); on-disk files read by the reindex path were already
validated at upload time, so the loader reads exact bounded bytes without a
second size check. ``workspace_id`` reuses the shared ``DEFAULT_WORKSPACE_ID``
scope so source identity is stable across the graph and ingestion layers.
"""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path, PurePosixPath

from backend.core.documents import SourceFile
from backend.core.graph import DEFAULT_WORKSPACE_ID
from backend.loaders.markdown_source import (
    DocumentEncodingError,
    DocumentReadError,
    resolve_markdown_path,
    validate_markdown_name,
)

MARKDOWN_MEDIA_TYPE = "text/markdown"


def _normalize_relative_path(file_name: str) -> str:
    """Normalize one validated single-segment filename to a POSIX path.

    ``validate_markdown_name`` already rejects separators, absolute paths and
    drive letters, so the input is one safe segment. Normalization keeps the
    public contract explicit and future-proof against multi-segment sources.
    """
    return PurePosixPath(file_name).as_posix()


def _derive_source_id(*, workspace_id: str, relative_path: str) -> str:
    """Stable digest of workspace plus normalized locator, independent of content."""
    payload = f"{workspace_id}\0{relative_path}".encode("utf-8")
    return sha256(payload).hexdigest()


def load_source_file(
    *,
    file_name: str,
    workspace_id: str = DEFAULT_WORKSPACE_ID,
    root: Path | None = None,
) -> SourceFile:
    """Read bounded source bytes once and return an immutable ``SourceFile``."""
    validate_markdown_name(file_name)
    path = resolve_markdown_path(file_name=file_name, root=root)
    try:
        raw_bytes = path.read_bytes()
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
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as error:
        raise DocumentEncodingError("The document must be valid UTF-8.") from error
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    content = normalized.encode("utf-8")

    relative_path = _normalize_relative_path(file_name)
    content_hash = sha256(content).hexdigest()
    return SourceFile(
        workspace_id=workspace_id,
        source_id=_derive_source_id(
            workspace_id=workspace_id, relative_path=relative_path
        ),
        file_name=file_name,
        relative_path=relative_path,
        media_type=MARKDOWN_MEDIA_TYPE,
        content=content,
        content_hash=content_hash,
        source_version=content_hash,
    )


class SourceFileLoader:
    """Read one Markdown source file as an immutable ``SourceFile``.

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

