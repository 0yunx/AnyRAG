"""Configuration validation stays offline and never reads a developer's `.env`."""

from pathlib import Path

import pytest

from backend.composition import RagConfigurationError, build_graph_dependencies, load_settings
from backend.workflows.gc_runtime import GraphGcRunner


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
    assert settings.chunking.tokenizer_path == Path("data/models/bge-m3/tokenizer.json")
    assert settings.chunking.max_tokens == 800
    assert settings.chunking.overlap_tokens == 100
    assert settings.storage.sqlite_database_url == "sqlite:///data/anyrag.sqlite3"
    assert settings.llm.model == "test-chat-model"
    assert settings.rerank.candidate_top_k == 20
    assert settings.invocation_log.directory.as_posix() == "data/logs"
    assert settings.graph.workspace_id == "default"
    assert settings.graph.entity_score_threshold is None
    assert settings.graph.aware_retrieval_enabled
    assert settings.graph.related_chunk_selection == "VECTOR"
    assert settings.graph.entity_context_max_tokens == 2000
    assert settings.graph.relation_context_max_tokens == 3000
    assert not settings.local_reranker.enabled


def test_settings_reject_wrong_model_and_unsafe_base_url() -> None:
    with pytest.raises(RagConfigurationError):
        load_settings(_environment(EMBEDDING_MODEL="other"))
    with pytest.raises(RagConfigurationError):
        load_settings(_environment(EMBEDDING_BASE_URL="http://example.test/v1"))
    with pytest.raises(RagConfigurationError):
        load_settings(_environment(LLM_BASE_URL="http://example.test/v1"))
    with pytest.raises(RagConfigurationError):
        load_settings(_environment(CHUNK_MAX_TOKENS="100", CHUNK_OVERLAP_TOKENS="100"))
    with pytest.raises(RagConfigurationError):
        load_settings(_environment(RERANK_CANDIDATE_TOP_K="51"))
    with pytest.raises(RagConfigurationError):
        load_settings(_environment(INVOCATION_LOG_DIRECTORY=" "))


def test_settings_reject_non_allowlisted_local_reranker_revision() -> None:
    with pytest.raises(RagConfigurationError):
        load_settings(_environment(LOCAL_RERANKER_MODEL_REPO="other/model"))
    with pytest.raises(RagConfigurationError):
        load_settings(_environment(LOCAL_RERANKER_PINNED_REVISION="main"))


def test_settings_validate_graph_aware_retrieval_options() -> None:
    settings = load_settings(
        _environment(
            GRAPH_AWARE_RETRIEVAL_ENABLED="false",
            GRAPH_RELATED_CHUNK_SELECTION="weight",
        )
    )
    assert not settings.graph.aware_retrieval_enabled
    assert settings.graph.related_chunk_selection == "WEIGHT"

    with pytest.raises(RagConfigurationError):
        load_settings(_environment(GRAPH_RELATED_CHUNK_SELECTION="random"))
    with pytest.raises(RagConfigurationError):
        load_settings(
            _environment(
                GRAPH_ENTITY_CONTEXT_MAX_TOKENS="6000",
                GRAPH_RELATION_CONTEXT_MAX_TOKENS="5000",
            )
        )


def test_graph_composition_builds_runtime_gc_runner(tmp_path: Path) -> None:
    settings = load_settings(
        _environment(
            CHROMA_PERSIST_DIRECTORY=str(tmp_path / "chroma"),
            SQLITE_DATABASE_URL=f"sqlite:///{(tmp_path / 'anyrag.sqlite3').as_posix()}",
            INVOCATION_LOG_DIRECTORY=str(tmp_path / "logs"),
            LOCAL_RERANKER_MODEL_PATH=str(tmp_path / "models"),
        )
    )

    dependencies = build_graph_dependencies(settings)

    assert isinstance(dependencies.gc_runner, GraphGcRunner)
