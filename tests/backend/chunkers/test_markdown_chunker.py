"""Offline behavior checks for heading-first Markdown chunking."""

from backend.chunkers.markdown_chunker import CharacterTokenizer, chunk_markdown
from backend.loaders.markdown_source import MarkdownDocument
from backend.workflows.llamaindex_nodes import markdown_chunk_to_text_node


def _document(text: str) -> MarkdownDocument:
    return MarkdownDocument("document", "guide.md", "guide.md", "abcdef123456", text)


def test_heading_sections_are_packed_without_changing_source_text() -> None:
    document = _document("# One\nA\n## Two\nB\n")
    chunks = chunk_markdown(document=document, max_tokens=100, overlap_tokens=10)
    assert len(chunks) == 1
    assert chunks[0].text == document.text
    assert markdown_chunk_to_text_node(chunks[0]).node_id == chunks[0].chunk_id


def test_oversized_section_uses_exact_overlap_and_stable_ids() -> None:
    document = _document("# Title\nabcdefghij")
    chunks = chunk_markdown(document=document, tokenizer=CharacterTokenizer(), max_tokens=8, overlap_tokens=2)
    assert [chunk.chunk_id for chunk in chunks] == [
        "document:abcdef123456:0", "document:abcdef123456:1", "document:abcdef123456:2"
    ]
    assert all(left.text[-2:] == right.text[:2] for left, right in zip(chunks, chunks[1:]))
    assert all(len(chunk.text) <= 8 for chunk in chunks)


def test_empty_document_emits_no_chunks() -> None:
    assert chunk_markdown(document=_document(" \n")) == ()
