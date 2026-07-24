"""Golden regression baseline for the current Markdown ingestion pipeline.

Locks the pre-migration Chunk + TextNode projection so the unified-parser
migration can prove byte-for-byte parity. Uses the offline OffsetTokenizer
(char-level, deterministic) so the baseline is stable without the BGE model.

Regenerate baselines after an intentional behavior change:
    UPDATE_GOLDEN=1 uv run pytest tests/backend/chunkers/test_markdown_golden_baseline.py
"""

from __future__ import annotations

import json
from hashlib import sha256
from pathlib import Path

import pytest

from backend.chunkers.markdown_chunker import TokenizedText, chunk_markdown
from backend.loaders.markdown_source import MarkdownDocument
from backend.preprocess.markdown_cleaner import clean_markdown
from backend.workflows.llamaindex_nodes import markdown_chunk_to_text_node

FIXTURE_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "markdown"
GOLDEN_DIR = FIXTURE_DIR / "golden"
MAX_TOKENS = 40
OVERLAP_TOKENS = 5


class OffsetTokenizer:
    model_id = "test/offset"
    fingerprint = "offset-v1"

    def encode(self, text: str) -> TokenizedText:
        return TokenizedText(
            tuple(range(len(text))),
            tuple((index, index + 1) for index in range(len(text))),
        )


def _document(file_name: str, text: str) -> MarkdownDocument:
    return MarkdownDocument(
        document_id=sha256(file_name.encode("utf-8")).hexdigest(),
        file_name=file_name,
        relative_path=file_name,
        content_hash=sha256(text.encode("utf-8")).hexdigest(),
        text=text,
    )


def _project(file_name: str, text: str) -> dict:
    document = _document(file_name, text)
    cleaned = clean_markdown(text)
    chunks = chunk_markdown(
        document=document,
        tokenizer=OffsetTokenizer(),
        max_tokens=MAX_TOKENS,
        overlap_tokens=OVERLAP_TOKENS,
    )
    chunk_dicts = []
    node_dicts = []
    for chunk in chunks:
        node = markdown_chunk_to_text_node(chunk)
        chunk_dicts.append(
            {
                "chunk_index": chunk.chunk_index,
                "chunk_id": chunk.chunk_id,
                "token_count": chunk.token_count,
                "heading_path": list(chunk.heading_path),
                "start_offset": chunk.start_offset,
                "end_offset": chunk.end_offset,
                "text": chunk.text,
                "chunking_policy_version": chunk.chunking_policy_version,
                "content_hash": chunk.content_hash,
                "document_id": chunk.document_id,
                "source_path": chunk.source_path,
            }
        )
        node_dicts.append(
            {
                "node_id": node.node_id,
                "text": node.text,
                "metadata": dict(node.metadata),
            }
        )
    return {
        "file_name": file_name,
        "raw_text": text,
        "raw_len": len(text),
        "cleaned_text": cleaned.text,
        "cleaned_len": len(cleaned.text),
        "boundaries_count": len(cleaned.source_boundaries),
        "max_tokens": MAX_TOKENS,
        "overlap_tokens": OVERLAP_TOKENS,
        "chunks": chunk_dicts,
        "nodes": node_dicts,
    }


def _serialize(projection: dict) -> str:
    return json.dumps(projection, ensure_ascii=False, sort_keys=True, indent=2) + "\n"


FIXTURES = sorted(p.name for p in FIXTURE_DIR.glob("*.md"))


@pytest.fixture(scope="module")
def update_golden() -> bool:
    import os

    return os.environ.get("UPDATE_GOLDEN") == "1"


@pytest.mark.parametrize("fixture_name", FIXTURES, ids=lambda name: name[:-3])
def test_golden_baseline(fixture_name: str, update_golden: bool) -> None:
    text = (FIXTURE_DIR / fixture_name).read_text(encoding="utf-8")
    projection = _project(fixture_name, text)
    golden_path = GOLDEN_DIR / f"{fixture_name}.json"

    if update_golden or not golden_path.exists():
        golden_path.write_text(_serialize(projection), encoding="utf-8")
        pytest.skip(f"regenerated golden baseline: {golden_path.name}")

    expected = json.loads(golden_path.read_text(encoding="utf-8"))
    assert projection == expected, (
        f"Markdown golden baseline drifted for {fixture_name}.\n"
        f"If this change is intentional, regenerate with "
        f"UPDATE_GOLDEN=1 and review the diff before committing."
    )
