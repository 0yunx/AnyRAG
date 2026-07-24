"""Unit tests for the unified-parser domain contracts.

Pins the construction invariants declared in
``.trellis/tasks/07-24-unified-parser-core/design.md``: span safety, block
index contiguity, unique IDs, chunk validity, and PreparedSourceSnapshot
cross-document invariants (unique document IDs / logical keys, source
ownership).
"""

from __future__ import annotations

import pytest

from backend.core.documents import (
    Chunk,
    ParsedDocument,
    PreparedDocument,
    PreparedSnapshotError,
    PreparedSourceSnapshot,
    SourceFile,
    SourceSpan,
    TableData,
    TextBlock,
)


def _span(source_id: str = "src-1") -> SourceSpan:
    return SourceSpan(source_id=source_id, relative_locator="doc.md", start_offset=0, end_offset=4)


def _block(block_index: int = 0, source_id: str = "src-1", text: str = "body") -> TextBlock:
    return TextBlock(
        block_id="b" + str(block_index),
        block_index=block_index,
        kind="prose",
        text=text,
        heading_path=(),
        spans=(_span(source_id),),
    )


def _boundaries_for(blocks: tuple[TextBlock, ...]) -> tuple[int, ...]:
    """Identity per-character boundary map for tests (no cleaning folds)."""
    return tuple(range(sum(len(b.text) for b in blocks) + 1))


def _parsed_document(
    document_id: str = "d1",
    logical_key: str = "k1",
    source_id: str = "src-1",
    blocks: tuple[TextBlock, ...] | None = None,
) -> ParsedDocument:
    blocks = blocks if blocks is not None else (_block(),)
    return ParsedDocument(
        document_id=document_id,
        source_id=source_id,
        logical_key=logical_key,
        parser_id="markdown",
        parser_version="1",
        content_hash="c" * 64,
        blocks=blocks,
        source_boundaries=_boundaries_for(blocks),
    )


def _chunk(chunk_index: int = 0, document_id: str = "d1") -> Chunk:
    return Chunk(
        document_id=document_id,
        chunk_id="ch" + str(chunk_index),
        chunk_index=chunk_index,
        text="chunk text",
        source_path="doc.md",
        content_hash="c" * 64,
        chunking_policy_version="markdown-clean-bge-v2",
        token_count=2,
        heading_path=(),
        start_offset=0,
        end_offset=10,
        source_id="src-1",
        source_version="v1",
        contributing_block_ids=("b0",),
        spans=(_span(),),
    )


def _source_file(source_id: str = "src-1") -> SourceFile:
    return SourceFile(
        workspace_id="ws",
        source_id=source_id,
        file_name="doc.md",
        relative_path="doc.md",
        media_type="text/markdown",
        content=b"# Title\n",
        content_hash="c" * 64,
        source_version="v1",
    )


def test_source_span_rejects_end_before_start() -> None:
    with pytest.raises(PreparedSnapshotError):
        SourceSpan(source_id="src-1", relative_locator="doc.md", start_offset=5, end_offset=1)


def test_source_span_rejects_zero_page_number() -> None:
    with pytest.raises(PreparedSnapshotError):
        SourceSpan(source_id="src-1", relative_locator="doc.md", page_number=0)


def test_table_data_structured_requires_headers_and_rectangular_rows() -> None:
    with pytest.raises(PreparedSnapshotError):
        TableData(state="structured", faithful_text="x")
    with pytest.raises(PreparedSnapshotError):
        TableData(
            state="structured",
            faithful_text="x",
            headers=("a", "b"),
            rows=(("1",),),
        )
    TableData(state="structured", faithful_text="x", headers=("a", "b"), rows=(("1", "2"),))


def test_text_block_requires_table_data_for_table_kind() -> None:
    with pytest.raises(PreparedSnapshotError):
        TextBlock(
            block_id="t",
            block_index=0,
            kind="table",
            text="| a |\n| - |",
            heading_path=(),
            spans=(_span(),),
        )


def test_parsed_document_rejects_non_contiguous_block_indexes() -> None:
    with pytest.raises(PreparedSnapshotError):
        ParsedDocument(
            document_id="d1",
            source_id="src-1",
            logical_key="k1",
            parser_id="markdown",
            parser_version="1",
            content_hash="c" * 64,
            blocks=(_block(0), _block(2)),
            source_boundaries=_boundaries_for((_block(0), _block(2))),
        )


def test_parsed_document_rejects_duplicate_block_ids() -> None:
    same_id_block_0 = TextBlock(
        block_id="dup",
        block_index=0,
        kind="prose",
        text="a",
        heading_path=(),
        spans=(_span(),),
    )
    same_id_block_1 = TextBlock(
        block_id="dup",
        block_index=1,
        kind="prose",
        text="b",
        heading_path=(),
        spans=(_span(),),
    )
    with pytest.raises(PreparedSnapshotError):
        ParsedDocument(
            document_id="d1",
            source_id="src-1",
            logical_key="k1",
            parser_id="markdown",
            parser_version="1",
            content_hash="c" * 64,
            blocks=(same_id_block_0, same_id_block_1),
            source_boundaries=_boundaries_for((same_id_block_0, same_id_block_1)),
        )


def test_chunk_rejects_blank_text_and_non_positive_token_count() -> None:
    with pytest.raises(PreparedSnapshotError):
        Chunk(
            document_id="d1",
            chunk_id="ch0",
            chunk_index=0,
            text="   ",
            source_path="doc.md",
            content_hash="c" * 64,
            chunking_policy_version="v1",
            token_count=1,
            heading_path=(),
            start_offset=0,
            end_offset=1,
            source_id="src-1",
            source_version="v1",
            contributing_block_ids=("b0",),
            spans=(_span(),),
        )
    with pytest.raises(PreparedSnapshotError):
        Chunk(
            document_id="d1",
            chunk_id="ch0",
            chunk_index=0,
            text="body",
            source_path="doc.md",
            content_hash="c" * 64,
            chunking_policy_version="v1",
            token_count=0,
            heading_path=(),
            start_offset=0,
            end_offset=1,
            source_id="src-1",
            source_version="v1",
            contributing_block_ids=("b0",),
            spans=(_span(),),
        )


def test_prepared_document_pairs_chunks_and_rejects_mismatched_owner() -> None:
    PreparedDocument(document=_parsed_document(), chunks=(_chunk(0),))
    with pytest.raises(PreparedSnapshotError):
        PreparedDocument(
            document=_parsed_document(document_id="d1"),
            chunks=(_chunk(0, document_id="other"),),
        )


def test_prepared_snapshot_rejects_duplicate_document_ids() -> None:
    prepared = (
        PreparedDocument(document=_parsed_document(document_id="d1", logical_key="k1"), chunks=()),
        PreparedDocument(document=_parsed_document(document_id="d1", logical_key="k2"), chunks=()),
    )
    with pytest.raises(PreparedSnapshotError):
        PreparedSourceSnapshot(
            source=_source_file(),
            parser_id="markdown",
            parser_version="1",
            chunking_policy_identity="v1",
            prepared_documents=prepared,
        )


def test_prepared_snapshot_rejects_duplicate_logical_keys() -> None:
    prepared = (
        PreparedDocument(document=_parsed_document(document_id="d1", logical_key="dup"), chunks=()),
        PreparedDocument(document=_parsed_document(document_id="d2", logical_key="dup"), chunks=()),
    )
    with pytest.raises(PreparedSnapshotError):
        PreparedSourceSnapshot(
            source=_source_file(),
            parser_id="markdown",
            parser_version="1",
            chunking_policy_identity="v1",
            prepared_documents=prepared,
        )


def test_prepared_snapshot_rejects_document_from_a_different_source() -> None:
    prepared = (
        PreparedDocument(
            document=_parsed_document(document_id="d1", source_id="other"), chunks=()
        ),
    )
    with pytest.raises(PreparedSnapshotError):
        PreparedSourceSnapshot(
            source=_source_file(source_id="src-1"),
            parser_id="markdown",
            parser_version="1",
            chunking_policy_identity="v1",
            prepared_documents=prepared,
        )


def test_prepared_snapshot_accepts_zero_documents() -> None:
    snapshot = PreparedSourceSnapshot(
        source=_source_file(),
        parser_id="markdown",
        parser_version="1",
        chunking_policy_identity="v1",
        prepared_documents=(),
    )
    assert snapshot.prepared_documents == ()


