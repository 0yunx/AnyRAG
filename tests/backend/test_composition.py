"""Configuration validation stays offline and never reads a developer's `.env`."""

import pytest

from backend.composition import RagConfigurationError, load_settings


def _environment(**overrides: str) -> dict[str, str]:
    values = {
        "EMBEDDING_API_KEY": "test-key",
        "EMBEDDING_BASE_URL": "https://example.test/v1",
        "EMBEDDING_MODEL": "BAAI/bge-m3",
        "EMBEDDING_BATCH_SIZE": "8",
        "CHROMA_PERSIST_DIRECTORY": "data/chroma",
        "SQLITE_DATABASE_URL": "sqlite:///data/anyrag.sqlite3",
        "LLM_API_KEY": "test-key",
        "LLM_BASE_URL": "https://example.test/v1",
        "LLM_MODEL": "test-chat-model",
        "COHERE_API_KEY": "test-cohere-key",
        "COHERE_RERANK_MODEL": "rerank-test-model",
        "RERANK_CANDIDATE_TOP_K": "20",
    }
    values.update(overrides)
    return values


def test_settings_accept_mvp_values_without_reading_a_developer_env() -> None:
    settings = load_settings(_environment())
    assert settings.embedding.batch_size == 8
    assert settings.storage.sqlite_database_url == "sqlite:///data/anyrag.sqlite3"
    assert settings.llm.model == "test-chat-model"
    assert settings.rerank.candidate_top_k == 20
    assert settings.invocation_log.directory.as_posix() == "data/logs"
    assert settings.graph.workspace_id == "default"
    assert settings.graph.entity_score_threshold is None
    assert not settings.local_reranker.enabled


def test_settings_reject_wrong_model_and_unsafe_base_url() -> None:
    with pytest.raises(RagConfigurationError):
        load_settings(_environment(EMBEDDING_MODEL="other"))
    with pytest.raises(RagConfigurationError):
        load_settings(_environment(EMBEDDING_BASE_URL="http://example.test/v1"))
    with pytest.raises(RagConfigurationError):
        load_settings(_environment(LLM_BASE_URL="http://example.test/v1"))
    with pytest.raises(RagConfigurationError):
        load_settings(_environment(RERANK_CANDIDATE_TOP_K="51"))
    with pytest.raises(RagConfigurationError):
        load_settings(_environment(INVOCATION_LOG_DIRECTORY=" "))


def test_settings_reject_non_allowlisted_local_reranker_revision() -> None:
    with pytest.raises(RagConfigurationError):
        load_settings(_environment(LOCAL_RERANKER_MODEL_REPO="other/model"))
    with pytest.raises(RagConfigurationError):
        load_settings(_environment(LOCAL_RERANKER_PINNED_REVISION="main"))
