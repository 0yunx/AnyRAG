"""Network-free checks for the first LlamaIndex integration boundary."""

import pytest
from llama_index.core import Settings
from llama_index.core.embeddings.mock_embed_model import MockEmbedding
from llama_index.core.vector_stores.simple import SimpleVectorStore

from backend.core.contracts import MarkdownChunk, RagIngestionError
from backend.workflows.llamaindex_index import create_storage_context, create_vector_index
from backend.workflows.llamaindex_nodes import markdown_chunk_to_text_node


def _chunk(**overrides: object) -> MarkdownChunk:
    # Added shared fixture helper: tests vary one contract field without duplicating provenance.
    values: dict[str, object] = {
        "document_id": "document-1", "chunk_id": "document-1:abcdef123456:0",
        "chunk_index": 0, "text": "# Hello\n\nAnyRAG", "source_path": "guide.md",
        "content_hash": "abcdef123456", "chunking_policy_version": "markdown-heading-v1",
        "token_count": 5, "heading_path": ("Hello",), "start_offset": 0,
        "end_offset": len("# Hello\n\nAnyRAG"),
    }
    values.update(overrides)
    return MarkdownChunk(**values)  # type: ignore[arg-type]


def test_chunk_maps_to_traceable_text_node() -> None:
    node = markdown_chunk_to_text_node(_chunk())
    assert node.node_id == "document-1:abcdef123456:0"
    assert node.text == "# Hello\n\nAnyRAG"
    assert node.metadata["source_path"] == "guide.md"
    assert node.metadata["heading_path"] == '["Hello"]'
    assert node.metadata["start_offset"] == 0


@pytest.mark.parametrize("overrides", [{"text": "  "}, {"source_path": "../secret.md"}])
def test_invalid_chunk_is_rejected(overrides: dict[str, object]) -> None:
    with pytest.raises(RagIngestionError):
        markdown_chunk_to_text_node(_chunk(**overrides))


def test_empty_index_uses_injected_dependencies_without_global_settings() -> None:
    # Read the cache directly: the public property would itself resolve OpenAI's default model.
    previous_embedding = Settings._embed_model
    store = SimpleVectorStore()
    context = create_storage_context(vector_store=store)
    index = create_vector_index(storage_context=context, embed_model=MockEmbedding(embed_dim=8))
    assert index.storage_context.vector_store is store
    assert Settings._embed_model is previous_embedding
