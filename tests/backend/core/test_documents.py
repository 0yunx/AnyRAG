"""Unit tests for the unified-parser domain contracts.

Pins the construction invariants declared in
``.trellis/tasks/07-24-unified-parser-core/design.md``: span safety, block
index contiguity, unique IDs, chunk validity, and PreparedSourceSnapshot
cross-document invariants (unique document IDs / logical keys, source
ownership).
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from backend.core.documents import (
    Chunk,
    ParseDiagnostic,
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
    blocks = blocks if blocks is not None else (_block(source_id=source_id),)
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


def test_source_span_supports_typed_row_and_offset_basis() -> None:
    span = SourceSpan(
        source_id="src-1",
        relative_locator="rows.csv",
        row_number=3,
        start_offset=4,
        end_offset=9,
        offset_basis="parsed_character",
    )

    assert span.row_number == 3
    assert span.offset_basis == "parsed_character"


def test_source_span_rejects_page_and_row_together() -> None:
    with pytest.raises(PreparedSnapshotError, match="both a page and a row"):
        SourceSpan(
            source_id="src-1",
            relative_locator="doc.pdf",
            page_number=1,
            row_number=1,
        )


def test_parse_diagnostic_is_allowlisted_and_one_based() -> None:
    diagnostic = ParseDiagnostic(
        code="OCR_SKIPPED_PAGE",
        severity="warning",
        source_id="src-1",
        relative_locator="doc.pdf",
        page_number=2,
    )

    assert diagnostic.page_number == 2
    with pytest.raises(PreparedSnapshotError, match="allowlisted"):
        ParseDiagnostic(
            code="RAW_PROVIDER_WARNING",
            severity="warning",
            source_id="src-1",
            relative_locator="doc.pdf",
        )


def test_source_span_offsets_must_be_both_present_or_both_absent() -> None:
    with pytest.raises(PreparedSnapshotError, match="both be present"):
        SourceSpan(source_id="src-1", relative_locator="doc.md", start_offset=0)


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


def test_text_only_table_rejects_guessed_structure() -> None:
    with pytest.raises(PreparedSnapshotError, match="Text-only tables"):
        TableData(state="text_only", faithful_text="| a |", headers=("a",))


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


def test_chunk_rejects_invalid_identity_and_negative_offsets() -> None:
    with pytest.raises(PreparedSnapshotError, match="content and policy"):
        replace(_chunk(), content_hash="")
    with pytest.raises(PreparedSnapshotError, match="non-negative"):
        replace(_chunk(), start_offset=-1)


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


def test_prepared_snapshot_rejects_cross_document_block_and_chunk_id_collisions() -> None:
    first_document = _parsed_document(document_id="d1", logical_key="k1")
    second_block = replace(_block(), block_id="b1")
    second_document = _parsed_document(
        document_id="d2",
        logical_key="k2",
        blocks=(second_block,),
    )
    duplicate_chunks = (
        PreparedDocument(first_document, (_chunk(document_id="d1"),)),
        PreparedDocument(
            second_document,
            (
                replace(
                    _chunk(document_id="d2"),
                    contributing_block_ids=("b1",),
                ),
            ),
        ),
    )
    with pytest.raises(PreparedSnapshotError, match="Chunk IDs"):
        PreparedSourceSnapshot(
            source=_source_file(),
            parser_id="markdown",
            parser_version="1",
            chunking_policy_identity="v1",
            prepared_documents=duplicate_chunks,
        )

    duplicate_blocks = (
        PreparedDocument(first_document, ()),
        PreparedDocument(
            replace(second_document, blocks=(_block(),)),
            (),
        ),
    )
    with pytest.raises(PreparedSnapshotError, match="TextBlock IDs"):
        PreparedSourceSnapshot(
            source=_source_file(),
            parser_id="markdown",
            parser_version="1",
            chunking_policy_identity="v1",
            prepared_documents=duplicate_blocks,
        )


def test_prepared_snapshot_rejects_document_from_a_different_source() -> None:
    prepared = (
        PreparedDocument(document=_parsed_document(document_id="d1", source_id="other"), chunks=()),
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


def test_prepared_snapshot_rejects_indexable_document_without_chunks() -> None:
    with pytest.raises(PreparedSnapshotError, match="must produce at least one Chunk"):
        PreparedSourceSnapshot(
            source=_source_file(),
            parser_id="markdown",
            parser_version="1",
            chunking_policy_identity="v1",
            prepared_documents=(
                PreparedDocument(document=_parsed_document(), chunks=()),
            ),
        )


def test_prepared_snapshot_accepts_heading_only_document_without_chunks() -> None:
    heading = replace(_block(text="# Heading\n"), kind="heading")
    document = _parsed_document(blocks=(heading,))
    snapshot = PreparedSourceSnapshot(
        source=_source_file(),
        parser_id="markdown",
        parser_version="1",
        chunking_policy_identity="v1",
        prepared_documents=(PreparedDocument(document=document, chunks=()),),
    )
    assert snapshot.prepared_documents[0].chunks == ()


def test_domain_rejects_unsafe_or_cross_source_provenance() -> None:
    with pytest.raises(PreparedSnapshotError, match="safe relative"):
        SourceSpan(source_id="src-1", relative_locator="../secret.md")

    with pytest.raises(PreparedSnapshotError, match="TextBlock source span"):
        _parsed_document(blocks=(_block(source_id="other"),))

    with pytest.raises(PreparedSnapshotError, match="Chunk source span"):
        replace(_chunk(), spans=(_span(source_id="other"),))


def test_prepared_document_rejects_unknown_contributing_block() -> None:
    with pytest.raises(PreparedSnapshotError, match="contributing block IDs"):
        PreparedDocument(
            document=_parsed_document(),
            chunks=(replace(_chunk(), contributing_block_ids=("missing",)),),
        )


def test_prepared_snapshot_rejects_parser_identity_mismatch() -> None:
    with pytest.raises(PreparedSnapshotError, match="Parser identity"):
        PreparedSourceSnapshot(
            source=_source_file(),
            parser_id="other-parser",
            parser_version="1",
            chunking_policy_identity="v1",
            prepared_documents=(PreparedDocument(document=_parsed_document(), chunks=(_chunk(),)),),
        )


def test_prepared_snapshot_rejects_chunk_source_snapshot_mismatch() -> None:
    source = _source_file()
    document = _parsed_document()
    with pytest.raises(PreparedSnapshotError, match="source path and version"):
        PreparedSourceSnapshot(
            source=source,
            parser_id="markdown",
            parser_version="1",
            chunking_policy_identity="v1",
            prepared_documents=(
                PreparedDocument(
                    document=document,
                    chunks=(replace(_chunk(), source_version="other-version"),),
                ),
            ),
        )
