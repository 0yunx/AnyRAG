"""Embedding validation is deterministic and never calls a hosted endpoint."""

import pytest

from backend.embeddings.openai_compatible import (
    EMBEDDING_DIMENSION,
    EmbeddingResponseError,
    validate_embedding_vectors,
)


def test_embedding_vectors_require_one_finite_bge_m3_vector_per_text() -> None:
    validate_embedding_vectors(texts=["first", "second"], vectors=[[0.0] * EMBEDDING_DIMENSION] * 2)


@pytest.mark.parametrize(
    ("texts", "vectors"),
    [
        (["text"], [[0.0] * (EMBEDDING_DIMENSION - 1)]),
        (["text"], [[float("nan")] * EMBEDDING_DIMENSION]),
        (["text"], []),
    ],
)
def test_invalid_embedding_vectors_are_rejected(
    texts: list[str], vectors: list[list[float]]
) -> None:
    with pytest.raises(EmbeddingResponseError):
        validate_embedding_vectors(texts=texts, vectors=vectors)
