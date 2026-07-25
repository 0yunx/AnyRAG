"""Unit tests for the shared -> legacy Markdown projection adapters."""

from __future__ import annotations

from backend.core.contracts import MarkdownChunk
from backend.core.documents import Chunk, SourceSpan
from backend.workflows.legacy_projection import to_markdown_chunk


def _chunk(
    *,
    document_id: str = "d1",
    chunk_id: str = "d1:abcdef012345:0",
    chunk_index: int = 0,
    text: str = "body",
    source_path: str = "doc.md",
    content_hash: str = "c" * 64,
    chunking_policy_version: str = "markdown-clean-bge-v2:abc",
    token_count: int = 4,
    heading_path: tuple[str, ...] = ("Guide",),
    start_offset: int = 0,
    end_offset: int = 4,
) -> Chunk:
    return Chunk(
        document_id=document_id,
        chunk_id=chunk_id,
        chunk_index=chunk_index,
        text=text,
        source_path=source_path,
        content_hash=content_hash,
        chunking_policy_version=chunking_policy_version,
        token_count=token_count,
        heading_path=heading_path,
        start_offset=start_offset,
        end_offset=end_offset,
        source_id="src-1",
        source_version="v1",
        contributing_block_ids=("b0",),
        spans=(
            SourceSpan(
                source_id="src-1",
                relative_locator=source_path,
                start_offset=start_offset,
                end_offset=end_offset,
            ),
        ),
    )


def test_to_markdown_chunk_projects_legacy_fields_byte_for_byte() -> None:
    chunk = _chunk()
    legacy = to_markdown_chunk(chunk)
    assert isinstance(legacy, MarkdownChunk)
    assert legacy.document_id == chunk.document_id
    assert legacy.chunk_id == chunk.chunk_id
    assert legacy.chunk_index == chunk.chunk_index
    assert legacy.text == chunk.text
    assert legacy.source_path == chunk.source_path
    assert legacy.content_hash == chunk.content_hash
    assert legacy.chunking_policy_version == chunk.chunking_policy_version
    assert legacy.token_count == chunk.token_count
    assert legacy.heading_path == chunk.heading_path
    assert legacy.start_offset == chunk.start_offset
    assert legacy.end_offset == chunk.end_offset


def test_to_markdown_chunk_drops_additive_provenance() -> None:
    """Legacy publishers never read source_id/source_version/block_ids/spans."""
    chunk = _chunk()
    legacy = to_markdown_chunk(chunk)
    assert not hasattr(legacy, "source_id")
    assert not hasattr(legacy, "source_version")
    assert not hasattr(legacy, "contributing_block_ids")
    assert not hasattr(legacy, "spans")


def test_to_markdown_chunk_is_pure_and_preserves_identity_across_calls() -> None:
    chunk = _chunk(chunk_index=2, text="second")
    first = to_markdown_chunk(chunk)
    second = to_markdown_chunk(chunk)
    assert first == second
    assert first.chunk_index == 2
    assert first.text == "second"



def test_to_markdown_document_projects_publisher_read_fields_verbatim() -> None:
    """The direct/graph publishers read document_id/relative_path/content_hash."""
    from backend.core.documents import (
        Chunk,
        ParsedDocument,
        PreparedDocument,
        SourceFile,
        SourceSpan,
        TextBlock,
    )
    from backend.loaders.markdown_source import MarkdownDocument
    from backend.workflows.legacy_projection import to_markdown_document

    span = SourceSpan(source_id="src-1", relative_locator="guide.md", start_offset=0, end_offset=5)
    block = TextBlock(
        block_id="d1:b0",
        block_index=0,
        kind="prose",
        text="hello",
        heading_path=(),
        spans=(span,),
    )
    document = ParsedDocument(
        document_id="d1",
        source_id="src-1",
        logical_key="markdown",
        parser_id="markdown",
        parser_version="1",
        content_hash="c" * 64,
        blocks=(block,),
        source_boundaries=tuple(range(0, 6)),
        title=None,
    )
    chunk = Chunk(
        document_id="d1",
        chunk_id="d1:abcdef:0",
        chunk_index=0,
        text="hello",
        source_path="guide.md",
        content_hash="c" * 64,
        chunking_policy_version="markdown-clean-bge-v2:t",
        token_count=2,
        heading_path=(),
        start_offset=0,
        end_offset=5,
        source_id="src-1",
        source_version="v1",
        contributing_block_ids=("d1:b0",),
        spans=(span,),
    )
    prepared = PreparedDocument(document=document, chunks=(chunk,))
    source = SourceFile(
        workspace_id="default",
        source_id="src-1",
        file_name="guide.md",
        relative_path="guide.md",
        media_type="text/markdown",
        content=b"# guide\nhello\n",
        content_hash="c" * 64,
        source_version="v1",
    )

    legacy = to_markdown_document(prepared, source=source)

    assert isinstance(legacy, MarkdownDocument)
    assert legacy.document_id == document.document_id
    assert legacy.file_name == source.file_name
    assert legacy.relative_path == source.relative_path
    assert legacy.content_hash == document.content_hash
    assert legacy.text == "hello"  # reconstructed cleaned block text

