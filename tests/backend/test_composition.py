"""Configuration validation stays offline and never reads a developer's `.env`."""

import asyncio
from pathlib import Path
from typing import Any

import pytest

from backend.chunkers.document_chunker import TokenizedText
from backend.composition import (
    RagConfigurationError,
    build_graph_dependencies,
    build_indexing_dependencies,
    load_settings,
)
from backend.loaders import markdown_source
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
    assert settings.storage.vector_backend == "chroma"
    assert settings.storage.qdrant_url is None
    assert not settings.cache.enabled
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


def test_settings_validate_optional_qdrant_and_redis_without_connecting() -> None:
    settings = load_settings(
        _environment(
            VECTOR_STORE_BACKEND="qdrant",
            QDRANT_URL="http://localhost:6333",
            QDRANT_API_KEY="test-qdrant-key",
            REDIS_CACHE_ENABLED="true",
            REDIS_URL="redis://localhost:6379/0",
        )
    )
    assert settings.storage.vector_backend == "qdrant"
    assert settings.storage.qdrant_url == "http://localhost:6333"
    assert settings.storage.qdrant_api_key == "test-qdrant-key"
    assert settings.cache.enabled
    assert settings.cache.parser_ttl_seconds == 604800
    assert settings.cache.retrieval_ttl_seconds == 300

    with pytest.raises(RagConfigurationError):
        load_settings(_environment(VECTOR_STORE_BACKEND="qdrant"))
    with pytest.raises(RagConfigurationError):
        load_settings(_environment(VECTOR_STORE_BACKEND="other"))
    with pytest.raises(RagConfigurationError):
        load_settings(_environment(REDIS_CACHE_ENABLED="true", REDIS_URL="http://localhost:6379"))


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
    assert not settings.graph.unified_golden_parity_passed
    confirmed = load_settings(_environment(UNIFIED_GOLDEN_PARITY_PASSED="true"))
    assert confirmed.graph.unified_golden_parity_passed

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
    assert dependencies.chunk_store.identity.schema_version == "source-vector-v1"
    assert dependencies.entity_store.identity.schema_version == "source-vector-v1"
    assert dependencies.relation_store.identity.schema_version == "source-vector-v1"
    assert dependencies.chunk_store.identity.physical_name != (
        dependencies.chunk_store.identity.name
    )


def test_indexing_composition_builds_only_the_unified_prepare_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Tokenizer:
        model_id = "BAAI/bge-m3"
        fingerprint = "test-tokenizer"

        def encode(self, text: str) -> TokenizedText:
            return TokenizedText(
                tuple(range(len(text))),
                tuple((index, index + 1) for index in range(len(text))),
            )

    settings = load_settings(
        _environment(
            CHROMA_PERSIST_DIRECTORY=str(tmp_path / "chroma"),
            SQLITE_DATABASE_URL=f"sqlite:///{(tmp_path / 'anyrag.sqlite3').as_posix()}",
        )
    )
    (tmp_path / "guide.md").write_text("# Guide\nText.\n", encoding="utf-8")
    monkeypatch.setattr(markdown_source, "MVP_DOCUMENT_DIRECTORY", tmp_path)
    monkeypatch.setattr("backend.composition.load_settings", lambda: settings)
    monkeypatch.setattr(
        "backend.chunkers.document_chunker.HuggingFaceMarkdownTokenizer.from_file",
        classmethod(lambda _cls, **_: Tokenizer()),
    )

    dependencies = build_indexing_dependencies()
    snapshot = dependencies.ingestion_service.prepare("guide.md")

    assert dependencies.chunking_policy_identity.startswith("markdown-clean-bge-v2:")
    assert [parser.parser_id for parser in dependencies.ingestion_service.registry.parsers] == [
        "markdown",
        "pymupdf",
        "csv",
    ]
    assert snapshot.prepared_documents[0].document.title == "Guide"
    assert not hasattr(dependencies, "vector_store")
    assert not hasattr(dependencies, "repository")


def test_indexing_composition_wires_and_closes_enabled_parser_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Tokenizer:
        model_id = "BAAI/bge-m3"
        fingerprint = "test-tokenizer"

        def encode(self, text: str) -> TokenizedText:
            return TokenizedText(
                tuple(range(len(text))),
                tuple((index, index + 1) for index in range(len(text))),
            )

    class Backend:
        closed = False

        def get(self, key: str) -> None:
            del key
            return None

        def put(self, key: str, value: bytes, *, ttl_seconds: int) -> None:
            del key, value, ttl_seconds

        def close(self) -> None:
            self.closed = True

    backend = Backend()
    calls: list[tuple[str, int]] = []
    settings = load_settings(
        _environment(
            CHROMA_PERSIST_DIRECTORY=str(tmp_path / "chroma"),
            SQLITE_DATABASE_URL=f"sqlite:///{(tmp_path / 'anyrag.sqlite3').as_posix()}",
            REDIS_CACHE_ENABLED="true",
            REDIS_URL="redis://localhost:6379/0",
        )
    )
    monkeypatch.setattr("backend.composition.load_settings", lambda: settings)
    monkeypatch.setattr(
        "backend.chunkers.document_chunker.HuggingFaceMarkdownTokenizer.from_file",
        classmethod(lambda _cls, **_: Tokenizer()),
    )
    monkeypatch.setattr(
        "backend.cache.redis_backend.build_sync_redis_cache",
        lambda *, url, socket_timeout_seconds: (
            calls.append((url, socket_timeout_seconds)) or backend
        ),
    )

    dependencies = build_indexing_dependencies()
    assert calls == [("redis://localhost:6379/0", 2)]
    dependencies.ingestion_service.close()
    assert backend.closed


def test_graph_composition_selects_qdrant_and_closes_shared_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Client:
        closed = False

        def __init__(self, **kwargs: Any) -> None:
            self.kwargs = kwargs

        def close(self) -> None:
            self.closed = True

    class Store:
        def __init__(self, identity: Any) -> None:
            self.identity = identity

    client = Client()
    built: list[Any] = []
    settings = load_settings(
        _environment(
            VECTOR_STORE_BACKEND="qdrant",
            QDRANT_URL="http://localhost:6333",
            SQLITE_DATABASE_URL=f"sqlite:///{(tmp_path / 'anyrag.sqlite3').as_posix()}",
        )
    )
    monkeypatch.setattr("qdrant_client.QdrantClient", lambda **_kwargs: client)

    def build_store(*, identity: Any, **_kwargs: Any) -> Store:
        built.append(identity)
        return Store(identity)

    monkeypatch.setattr("backend.vector_store.qdrant_store.build_qdrant_store", build_store)

    dependencies = build_graph_dependencies(settings)
    assert [identity.kind for identity in built] == ["chunk", "entity", "relation"]
    asyncio.run(dependencies.close_infrastructure())
    assert client.closed
