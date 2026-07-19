"""Explicit paid/network smoke checks; never selected by default."""

from collections.abc import Mapping
import asyncio
import os

import pytest

from backend.composition import EmbeddingSettings, LlmSettings
from backend.embeddings.openai_compatible import AsyncOpenAICompatibleEmbeddingClient
from backend.extractors.openai_compatible import OpenAICompatibleKeywordModel
from backend.rerankers.cohere import CohereRemoteReranker
from backend.retrievers.graph_retrieval import parse_keyword_groups

pytestmark = pytest.mark.live


@pytest.fixture(scope="session")
def live_environment() -> Mapping[str, str]:
    if os.environ.get("RUN_LIVE_SMOKE_TESTS", "").casefold() != "true":
        pytest.fail(
            "Live smoke disabled: set RUN_LIVE_SMOKE_TESTS=true after reviewing provider cost."
        )
    return os.environ


def _required(environment: Mapping[str, str], *names: str) -> tuple[str, ...]:
    values = tuple(environment.get(name, "").strip() for name in names)
    missing = [
        name
        for name, value in zip(names, values, strict=True)
        if not value or value == "replace_me"
    ]
    if missing:
        pytest.fail(f"Live smoke prerequisites missing: {', '.join(missing)}")
    return values


def test_live_embedding_provider_returns_bge_m3_vector(
    live_environment: Mapping[str, str],
) -> None:
    api_key, base_url, model = _required(
        live_environment,
        "EMBEDDING_API_KEY",
        "EMBEDDING_BASE_URL",
        "EMBEDDING_MODEL",
    )
    client = AsyncOpenAICompatibleEmbeddingClient(
        EmbeddingSettings(api_key=api_key, base_url=base_url, model=model, batch_size=1)
    )
    vectors = asyncio.run(client.embed_texts(texts=["AnyRAG provider smoke test"]))
    assert len(vectors) == 1 and len(vectors[0]) == 1024


def test_live_llm_provider_returns_valid_keyword_schema(
    live_environment: Mapping[str, str],
) -> None:
    api_key, base_url, model = _required(
        live_environment, "LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL"
    )
    result = asyncio.run(
        OpenAICompatibleKeywordModel(
            LlmSettings(api_key=api_key, base_url=base_url, model=model)
        ).extract_keywords("How does Azure OAuth authentication work?")
    )
    assert parse_keyword_groups(result).usable


def test_live_remote_reranker_can_list_rerank_models(
    live_environment: Mapping[str, str],
) -> None:
    api_key, model = _required(live_environment, "COHERE_API_KEY", "COHERE_RERANK_MODEL")
    asyncio.run(CohereRemoteReranker(api_key=api_key, model=model).ping())
