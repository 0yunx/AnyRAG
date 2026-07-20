"""Offline behavior checks for structure-aware model-tokenized Markdown chunks."""

from pathlib import Path

import pytest
from tokenizers import Tokenizer
from tokenizers.models import WordLevel
from tokenizers.pre_tokenizers import Whitespace

from backend.chunkers.markdown_chunker import (
    ChunkPolicy,
    ChunkingError,
    HuggingFaceMarkdownTokenizer,
    MarkdownChunker,
    TokenizedText,
    chunk_markdown,
)
from backend.loaders.markdown_source import MarkdownDocument
from backend.parsers.markdown_blocks import scan_markdown_lines
from backend.workflows.llamaindex_nodes import markdown_chunk_to_text_node


class OffsetTokenizer:
    model_id = "test/offset"
    fingerprint = "offset-v1"

    def encode(self, text: str) -> TokenizedText:
        return TokenizedText(
            tuple(range(len(text))), tuple((index, index + 1) for index in range(len(text)))
        )


def _document(text: str) -> MarkdownDocument:
    return MarkdownDocument("document", "guide.md", "guide.md", "abcdef123456", text)


def test_heading_sections_are_packed_with_hierarchy_and_raw_offsets() -> None:
    document = _document("# One\nA\n## Two\nB\n")
    chunks = chunk_markdown(
        document=document, tokenizer=OffsetTokenizer(), max_tokens=100, overlap_tokens=10
    )
    assert len(chunks) == 1
    assert chunks[0].text == document.text
    assert chunks[0].heading_path == ("One",)
    assert (chunks[0].start_offset, chunks[0].end_offset) == (0, len(document.text))
    assert chunks[0].token_count == len(document.text)
    assert markdown_chunk_to_text_node(chunks[0]).node_id == chunks[0].chunk_id


def test_preamble_keeps_empty_heading_path_when_packed_with_a_section() -> None:
    document = _document("Intro.\n# Guide\nBody.\n")

    chunks = chunk_markdown(
        document=document, tokenizer=OffsetTokenizer(), max_tokens=100, overlap_tokens=10
    )

    assert len(chunks) == 1
    assert chunks[0].text == document.text
    assert chunks[0].heading_path == ()


def test_fenced_pseudo_heading_does_not_split_or_replace_heading_path() -> None:
    document = _document("# Real\n```python\n# not a heading\n```\n## Child\ntext\n")
    chunks = chunk_markdown(
        document=document, tokenizer=OffsetTokenizer(), max_tokens=45, overlap_tokens=5
    )
    assert len(chunks) == 2
    assert chunks[0].heading_path == ("Real",)
    assert chunks[1].heading_path == ("Real", "Child")
    assert chunks[0].text.endswith("```\n")


def test_oversized_section_uses_token_overlap_and_stable_ids() -> None:
    document = _document("abcdefghijklmnop")
    chunks = chunk_markdown(
        document=document, tokenizer=OffsetTokenizer(), max_tokens=8, overlap_tokens=2
    )
    assert [chunk.chunk_id for chunk in chunks] == [
        "document:abcdef123456:0",
        "document:abcdef123456:1",
        "document:abcdef123456:2",
    ]
    assert all(left.text[-2:] == right.text[:2] for left, right in zip(chunks, chunks[1:]))
    assert all(chunk.token_count <= 8 for chunk in chunks)
    assert [chunk.start_offset for chunk in chunks] == sorted(
        chunk.start_offset for chunk in chunks
    )


def test_oversized_section_splits_at_structure_before_windowing() -> None:
    document = _document(
        "# Guide\nA prose paragraph.\n\n```python\nprint('kept whole')\n```\n\nTail.\n"
    )
    chunks = chunk_markdown(
        document=document, tokenizer=OffsetTokenizer(), max_tokens=36, overlap_tokens=4
    )
    code_chunks = [chunk for chunk in chunks if "```python" in chunk.text]
    assert len(code_chunks) == 1
    assert code_chunks[0].text.count("```") == 2
    assert code_chunks[0].heading_path == ("Guide",)


def test_table_without_edge_pipes_is_one_structure_block() -> None:
    table = "name | value\n--- | ---\na | b\n"
    lines = scan_markdown_lines(table)
    assert [line.kind for line in lines] == ["table", "table", "table"]

    document = _document(f"Intro.\n\n{table}\nTail content that does not fit beside the table.\n")
    chunks = chunk_markdown(
        document=document,
        tokenizer=OffsetTokenizer(),
        max_tokens=len(table) + 1,
        overlap_tokens=2,
    )
    containing_table = [chunk for chunk in chunks if "--- | ---" in chunk.text]
    assert len(containing_table) == 1
    assert table.rstrip() in containing_table[0].text


@pytest.mark.parametrize("autolink", ["<https://example.com>", "<user@example.com>"])
def test_autolink_does_not_hide_following_heading(autolink: str) -> None:
    lines = scan_markdown_lines(f"{autolink}\n\n# Guide\nBody.\n")

    assert [line.kind for line in lines] == ["prose", "blank", "heading", "prose"]


def test_multiline_list_continuations_are_one_structure_block() -> None:
    markdown_list = "- first item\n  continued line\n\n  continued paragraph\n- second item\n"
    lines = scan_markdown_lines(markdown_list)
    assert [line.kind for line in lines if line.kind != "blank"] == [
        "list",
        "list",
        "list",
        "list",
    ]

    document = _document(
        f"Intro.\n\n{markdown_list}\nTail content that does not fit beside the list.\n"
    )
    chunks = chunk_markdown(
        document=document,
        tokenizer=OffsetTokenizer(),
        max_tokens=len(markdown_list) + 1,
        overlap_tokens=2,
    )
    containing_list = [chunk for chunk in chunks if "- first item" in chunk.text]
    assert len(containing_list) == 1
    assert markdown_list.rstrip() in containing_list[0].text


def test_policy_identity_changes_with_tokenizer_and_limits() -> None:
    tokenizer = OffsetTokenizer()
    baseline = MarkdownChunker(tokenizer, ChunkPolicy(20, 2)).policy_version
    assert baseline == MarkdownChunker(tokenizer, ChunkPolicy(20, 2)).policy_version
    assert baseline != MarkdownChunker(tokenizer, ChunkPolicy(21, 2)).policy_version

    class OtherTokenizer(OffsetTokenizer):
        fingerprint = "offset-v2"

    assert baseline != MarkdownChunker(OtherTokenizer(), ChunkPolicy(20, 2)).policy_version


def test_local_huggingface_tokenizer_counts_without_network(tmp_path: Path) -> None:
    tokenizer_file = tmp_path / "tokenizer.json"
    tokenizer = Tokenizer(WordLevel({"[UNK]": 0, "hello": 1, "world": 2}, unk_token="[UNK]"))
    tokenizer.pre_tokenizer = Whitespace()
    tokenizer.save(str(tokenizer_file))

    adapter = HuggingFaceMarkdownTokenizer.from_file(
        model_id="BAAI/bge-m3", tokenizer_path=tokenizer_file
    )
    encoded = adapter.encode("hello world")
    assert encoded.token_ids == (1, 2)
    assert encoded.offsets == ((0, 5), (6, 11))
    assert len(adapter.fingerprint) == 64
    chunks = chunk_markdown(
        document=_document("hello world hello world"),
        tokenizer=adapter,
        max_tokens=2,
        overlap_tokens=1,
    )
    assert all(chunk.token_count <= 2 for chunk in chunks)
    assert all(len(adapter.encode(chunk.text).token_ids) == chunk.token_count for chunk in chunks)


def test_invalid_tokenizer_offsets_are_rejected() -> None:
    class InvalidTokenizer(OffsetTokenizer):
        def encode(self, text: str) -> TokenizedText:
            return TokenizedText((1, 2), ((1, 2), (0, 1)))

    with pytest.raises(ChunkingError):
        chunk_markdown(
            document=_document("content"),
            tokenizer=InvalidTokenizer(),
            max_tokens=8,
            overlap_tokens=2,
        )


def test_empty_document_emits_no_chunks() -> None:
    assert chunk_markdown(document=_document(" \n"), tokenizer=OffsetTokenizer()) == ()


def test_heading_only_document_emits_no_chunks() -> None:
    assert (
        chunk_markdown(document=_document("# Heading\n## Child\n"), tokenizer=OffsetTokenizer())
        == ()
    )
