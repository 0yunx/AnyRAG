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
    settings_for_workspace,
)
from backend.loaders import markdown_source
from backend.workflows.gc_runtime import GraphGcRunner


def _environment(**overrides: str) -> dict[str, str]:
    values = {
        "EMBEDDING_BACKEND": "openai_compatible",
        "EMBEDDING_API_KEY": "test-key",
        "EMBEDDING_BASE_URL": "https://example.test/v1",
        "EMBEDDING_MODEL": "BAAI/bge-m3",
        "EMBEDDING_BATCH_SIZE": "8",
        "CHROMA_PERSIST_DIRECTORY": "data/chroma",
        "SQLITE_DATABASE_URL": "sqlite:///data/anyrag.sqlite3",
        "VECTOR_COLLECTION_PROFILE": "v1",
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
    assert settings.embedding.backend == "openai_compatible"
    assert settings.storage.vector_profile == "v1"
    assert settings.local_embedding.device == "cuda"
    assert settings.local_embedding.queue_capacity == 8
    assert not settings.hybrid_retrieval.sparse_enabled
    assert settings.hybrid_retrieval.rrf_k == 60
    assert settings.uvicorn_workers == 1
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
    assert not settings.auth.configured


def test_settings_accept_postgresql_metadata_store_urls() -> None:
    """Enterprise PostgreSQL deployments keep the same SQLITE_DATABASE_URL key."""
    plain = load_settings(_environment(SQLITE_DATABASE_URL="postgresql://u:p@db:5432/anyrag"))
    assert plain.storage.sqlite_database_url == "postgresql://u:p@db:5432/anyrag"

    explicit = load_settings(
        _environment(SQLITE_DATABASE_URL="postgresql+psycopg://u:p@db:5432/anyrag")
    )
    assert explicit.storage.sqlite_database_url == "postgresql+psycopg://u:p@db:5432/anyrag"


def test_settings_validate_static_authentication() -> None:
    settings = load_settings(
        _environment(
            AUTH_ACCOUNTS="admin:admin123,user1:secret",
            TOKEN_SECRET="test-secret",
            AUTH_DEFAULT_ACCOUNT="admin",
            WHITELIST_PATHS="/public,/demo/*",
        )
    )
    assert settings.auth.configured
    assert tuple(settings.auth.account_map) == ("admin", "user1")
    assert settings.auth.default_account == "admin"

    with pytest.raises(RagConfigurationError, match="TOKEN_SECRET"):
        load_settings(_environment(AUTH_ACCOUNTS="admin:admin123"))
    with pytest.raises(RagConfigurationError, match="AUTH_DEFAULT_ACCOUNT"):
        load_settings(
            _environment(
                AUTH_ACCOUNTS="admin:admin123",
                TOKEN_SECRET="test-secret",
                AUTH_DEFAULT_ACCOUNT="missing",
            )
        )


def test_workspace_settings_override_scope_and_namespace_logs() -> None:
    settings = load_settings(_environment(INVOCATION_LOG_DIRECTORY="data/logs"))

    tenant = settings_for_workspace(settings, "account-123")
    default = settings_for_workspace(settings, "default")

    assert tenant.graph.workspace_id == "account-123"
    assert tenant.invocation_log.directory.parent == Path("data/logs")
    assert tenant.invocation_log.directory != settings.invocation_log.directory
    assert default == settings


def test_settings_reject_unsupported_database_scheme() -> None:
    with pytest.raises(RagConfigurationError, match="SQLITE_DATABASE_URL"):
        load_settings(_environment(SQLITE_DATABASE_URL="mysql://u:p@host/db"))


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


def test_settings_accept_local_bge_m3_qdrant_v2_profile() -> None:
    settings = load_settings(
        _environment(
            EMBEDDING_BACKEND="local_bge_m3",
            EMBEDDING_API_KEY="",
            EMBEDDING_BASE_URL="",
            VECTOR_STORE_BACKEND="qdrant",
            VECTOR_COLLECTION_PROFILE="v2",
            QDRANT_URL="http://localhost:6333",
            HYBRID_SPARSE_ENABLED="true",
        )
    )

    assert settings.embedding.backend == "local_bge_m3"
    assert settings.embedding.api_key is None
    assert settings.storage.vector_profile == "v2"
    assert settings.graph.chunk_collection == "anyrag_chunks_graph_v2"
    assert settings.local_embedding.model_path == Path(".venv/models/bge-m3")
    assert settings.local_embedding.use_fp16
    assert settings.hybrid_retrieval.sparse_enabled
    assert settings.hybrid_retrieval.sparse_candidate_top_k == 20


def test_settings_default_sparse_backend_is_bge_m3() -> None:
    settings = load_settings(_environment())
    assert settings.hybrid_retrieval.sparse_backend == "bge_m3"


def test_settings_accept_bm25_backend_with_openai_compatible_embeddings() -> None:
    settings = load_settings(
        _environment(
            HYBRID_SPARSE_ENABLED="true",
            HYBRID_SPARSE_BACKEND="bm25",
        )
    )
    assert settings.hybrid_retrieval.sparse_enabled
    assert settings.hybrid_retrieval.sparse_backend == "bm25"
    assert settings.embedding.backend == "openai_compatible"


def test_settings_reject_invalid_sparse_backend() -> None:
    with pytest.raises(RagConfigurationError, match="HYBRID_SPARSE_BACKEND"):
        load_settings(_environment(HYBRID_SPARSE_BACKEND="spline"))


@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"EMBEDDING_BACKEND": "other"}, "EMBEDDING_BACKEND"),
        (
            {
                "EMBEDDING_BACKEND": "local_bge_m3",
                "VECTOR_STORE_BACKEND": "chroma",
                "VECTOR_COLLECTION_PROFILE": "v2",
            },
            "Qdrant v2",
        ),
        (
            {
                "EMBEDDING_BACKEND": "local_bge_m3",
                "VECTOR_STORE_BACKEND": "qdrant",
                "VECTOR_COLLECTION_PROFILE": "v1",
                "QDRANT_URL": "http://localhost:6333",
            },
            "Qdrant v2",
        ),
        ({"VECTOR_COLLECTION_PROFILE": "v2"}, "v1 vector profile"),
        ({"HYBRID_SPARSE_ENABLED": "true"}, "local_bge_m3"),
        ({"LOCAL_EMBEDDING_DEVICE": "auto"}, "cuda or cpu"),
        (
            {"LOCAL_EMBEDDING_DEVICE": "cpu", "LOCAL_EMBEDDING_USE_FP16": "true"},
            "false on cpu",
        ),
        ({"LOCAL_EMBEDDING_MODEL_PATH": "data/models/bge-m3"}, "project .venv"),
        ({"LOCAL_EMBEDDING_MODEL_REPO": "other/model"}, "not allowlisted"),
        ({"LOCAL_EMBEDDING_PINNED_REVISION": "main"}, "immutable"),
        ({"LOCAL_EMBEDDING_MAX_CONCURRENCY": "2"}, "between 1 and 1"),
        ({"UVICORN_WORKERS": "2"}, "between 1 and 1"),
    ],
)
def test_settings_reject_invalid_embedding_profiles(
    overrides: dict[str, str], message: str
) -> None:
    with pytest.raises(RagConfigurationError, match=message):
        load_settings(_environment(**overrides))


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
        "txt",
        "pymupdf",
        "csv",
        "openpyxl-xlsx",
        "python-docx",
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

def test_vision_settings_disabled_by_default_and_validated_when_enabled() -> None:
    disabled = load_settings(_environment())
    assert not disabled.vision.enabled

    enabled = load_settings(
        _environment(
            VISION_ENABLED="true",
            VISION_BASE_URL="https://api.x.ai/v1",
            VISION_API_KEY="test-vision-key",
            VISION_MODEL="grok-2-vision-1212",
        )
    )
    assert enabled.vision.enabled
    assert enabled.vision.model == "grok-2-vision-1212"
    assert enabled.vision.timeout_seconds == 60
    assert enabled.vision.max_images_per_source == 50
    assert enabled.vision.max_image_bytes == 4 * 1024 * 1024
    assert enabled.vision.concurrency == 2

    with pytest.raises(RagConfigurationError, match="VISION_API_KEY"):
        load_settings(
            _environment(
                VISION_ENABLED="true",
                VISION_BASE_URL="https://api.x.ai/v1",
                VISION_MODEL="grok-2-vision-1212",
            )
        )
    with pytest.raises(RagConfigurationError, match="VISION_BASE_URL"):
        load_settings(
            _environment(
                VISION_ENABLED="true",
                VISION_BASE_URL="http://insecure.test/v1",
                VISION_API_KEY="k",
                VISION_MODEL="m",
            )
        )
    with pytest.raises(RagConfigurationError, match="VISION_CONCURRENCY"):
        load_settings(
            _environment(
                VISION_ENABLED="true",
                VISION_BASE_URL="https://api.x.ai/v1",
                VISION_API_KEY="k",
                VISION_MODEL="m",
                VISION_CONCURRENCY="99",
            )
        )

def test_indexing_composition_injects_vision_describer_when_enabled(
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
            VISION_ENABLED="true",
            VISION_BASE_URL="https://api.x.ai/v1",
            VISION_API_KEY="test-vision-key",
            VISION_MODEL="grok-2-vision-1212",
        )
    )
    (tmp_path / "guide.md").write_text("# Guide\nText.\n", encoding="utf-8")
    monkeypatch.setattr(markdown_source, "MVP_DOCUMENT_DIRECTORY", tmp_path)
    monkeypatch.setattr("backend.composition.load_settings", lambda: settings)
    monkeypatch.setattr(
        "backend.chunkers.document_chunker.HuggingFaceMarkdownTokenizer.from_file",
        classmethod(lambda _cls, **_: Tokenizer()),
    )
    monkeypatch.setattr(
        "backend.vision.openai_compatible.OpenAICompatibleVisionDescriber.__init__",
        lambda self, _settings: None,
    )

    dependencies = build_indexing_dependencies()
    parsers = {
        parser.parser_id: parser for parser in dependencies.ingestion_service.registry.parsers
    }
    assert parsers["pymupdf"].image_describer is not None
    assert parsers["python-docx"].image_describer is not None
    assert parsers["pymupdf"].parser_version.endswith("-vision-grok-2-vision-1212")
    assert parsers["python-docx"].parser_version.endswith("-vision-grok-2-vision-1212")
    assert parsers["markdown"].parser_version == parsers["markdown"].parser_version.split("-vision-")[0]


def test_indexing_composition_keeps_offline_parsers_when_vision_disabled(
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
    settings = load_settings(_environment())
    (tmp_path / "guide.md").write_text("# Guide\nText.\n", encoding="utf-8")
    monkeypatch.setattr(markdown_source, "MVP_DOCUMENT_DIRECTORY", tmp_path)
    monkeypatch.setattr("backend.composition.load_settings", lambda: settings)
    monkeypatch.setattr(
        "backend.chunkers.document_chunker.HuggingFaceMarkdownTokenizer.from_file",
        classmethod(lambda _cls, **_: Tokenizer()),
    )

    dependencies = build_indexing_dependencies()
    parsers = {
        parser.parser_id: parser for parser in dependencies.ingestion_service.registry.parsers
    }
    assert parsers["pymupdf"].image_describer is None
    assert parsers["python-docx"].image_describer is None
    assert "-vision-" not in parsers["pymupdf"].parser_version
