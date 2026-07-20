# AnyRAG LlamaIndex Interface Contract

**Status:** MVP implementation contract  
**Evidence:** DeepWiki `run-llama/llama_index` at `7fd33e` (2026-07-06)  
**Learning material:** [DeepWiki 全章节学习导读](./llamaindex-deepwiki-learning-guide.md)
**MVP input contract:** [Markdown ingestion](./markdown-ingestion-design.md)

## 0. Non-negotiable boundary

```text
loaders → parsers → preprocess → chunkers → [this contract] → ChromaDB
                                                      ↓
                                            RAG answer + sources
LangChain Agent ────────────────────────typed RAG tool──────────────┘
```

| Owner | Must own | Must not own |
| --- | --- | --- |
| `loaders/`, `parsers/`, `preprocess/`, `chunkers/` | Source access, Markdown parsing, cleanup, chunk policy | LlamaIndex index/query APIs |
| `embeddings/` | Provider selection and concrete embedding adapter | Chroma collection lifecycle |
| `vector_store/` | Chroma client, collection lifecycle, LlamaIndex Chroma adapter | RAG prompt/synthesis |
| `workflows/` | Node mapping, index write/read, retrieval, answer synthesis | Environment reads, HTTP responses, Agent loop |
| `api/` | Pydantic HTTP DTOs and error mapping | Raw LlamaIndex objects |
| `agents/` (LangChain) | Tools, planning, Agent answer policy | `VectorStoreIndex`, Chroma client, response synthesis |

## 1. Shared types

```python
from dataclasses import dataclass
from typing import Literal, Mapping, Protocol, Sequence

from llama_index.core import StorageContext, VectorStoreIndex
from llama_index.core.base.embeddings.base import BaseEmbedding
from llama_index.core.llms import LLM
from llama_index.core.schema import TextNode
from llama_index.core.vector_stores.types import BasePydanticVectorStore

from embeddings.contracts import EmbeddingSettings
from persistence.contracts import SqliteSettings
from vector_store.contracts import CollectionIdentity


@dataclass(frozen=True)
class MarkdownChunk:
    document_id: str
    chunk_id: str                 # Stable; unique within the collection.
    chunk_index: int
    text: str                     # Non-blank raw Markdown slice; no MVP cleaning.
    source_path: str              # Relative to fixed data/documents directory.
    content_hash: str
    chunking_policy_version: str


@dataclass(frozen=True)
class RagSettings:
    llm_provider: str
    llm_model: str
    # Added composition fields: embedding/storage details stay in their owning contracts.
    embedding: EmbeddingSettings
    sqlite: SqliteSettings
    collection_identity: CollectionIdentity


@dataclass(frozen=True)
class RagDependencies:
    llm: LLM
    embed_model: BaseEmbedding
    vector_store: BasePydanticVectorStore
    storage_context: StorageContext


@dataclass(frozen=True)
class QueryOptions:
    similarity_top_k: int


@dataclass(frozen=True)
class IndexedChunk:
    document_id: str
    chunk_id: str
    vector_id: str


@dataclass(frozen=True)
class RagSource:
    document_id: str
    chunk_id: str
    source_path: str
    score: float | None
    text: str                     # Apply response-size policy before API output.


@dataclass(frozen=True)
class RagAnswer:
    status: Literal["answered", "no_match"]
    answer: str
    sources: Sequence[RagSource]
```

### Invariants

| Type | Required invariant | Failure |
| --- | --- | --- |
| `MarkdownChunk` | `document_id` is the SHA-256 of `source_path`; `chunk_id` is `{document_id}:{content_hash[:12]}:{chunk_index}`; `chunk_index` is contiguous and zero-based; `text` is a non-blank exact contiguous cleaned Markdown slice; `source_path` is normalized, POSIX-style, and relative to fixed `data/documents/`; `content_hash` is the SHA-256 of raw UTF-8 text; `token_count`, `heading_path`, and raw half-open `start_offset`/`end_offset` preserve model budget and provenance; `chunking_policy_version` identifies tokenizer, cleaning, and chunk rules | `RagIngestionError` |
| `RagSettings` | LLM values plus the linked embedding/storage contracts are valid; Chroma is the fixed local persistent collection | `RagConfigurationError` at startup |
| `RagDependencies` | all objects target the same embedding dimension and collection policy | `RagConfigurationError` |
| `RagAnswer` | status is `answered` or explicit `no_match`; source IDs refer to indexed project chunks; no raw LlamaIndex type escapes | `RagSynthesisError` |

## 2. Configuration interface

**Owner:** application composition module only.

```python
class RagConfigurationError(Exception): ...

def load_rag_settings() -> RagSettings:
    """Call load_dotenv(), read os.getenv(), validate, return immutable settings."""

def build_rag_dependencies(settings: RagSettings) -> RagDependencies:
    """Build LLM, embedding adapter, Chroma adapter, and StorageContext."""
```

| Function | Inputs | Output | May call | Must not call |
| --- | --- | --- | --- | --- |
| `load_rag_settings` | process `.env` | `RagSettings` | `load_dotenv`, `os.getenv` | LlamaIndex workflow/index APIs |
| `build_rag_dependencies` | validated `RagSettings` | `RagDependencies` | provider factories, Chroma factory, `StorageContext.from_defaults` | `Settings.llm = ...`, `Settings.embed_model = ...` |

Required environment names: `RAG_LLM_PROVIDER`, `RAG_LLM_MODEL`,
`EMBEDDING_API_KEY`, `EMBEDDING_BASE_URL`, `EMBEDDING_MODEL`,
`EMBEDDING_BATCH_SIZE`, `CHROMA_PERSIST_DIRECTORY`, and `SQLITE_DATABASE_URL`.
The local Chroma collection name is fixed by the embedding/storage contract;
its persistence directory is selected through `.env`. Provider secrets are
read only here and never returned in a DTO/log.

## 3. LlamaIndex construction interface

**Owner:** `workflows/` adapter, called only by the composition module.

```python
def create_storage_context(
    *,
    vector_store: BasePydanticVectorStore,
) -> StorageContext:
    """Create context with the explicit project-owned Chroma adapter."""

def create_vector_index(
    *,
    storage_context: StorageContext,
    embed_model: BaseEmbedding,
) -> VectorStoreIndex:
    """Create an empty index; nodes are added only through index_markdown_chunks."""
```

Required upstream call shape (verify against the pinned package in tests):

```python
storage_context = StorageContext.from_defaults(vector_store=vector_store)
index = VectorStoreIndex(
    nodes=[],
    storage_context=storage_context,
    embed_model=embed_model,
)
```

| Input | Source | Rule |
| --- | --- | --- |
| `vector_store` | `vector_store/` Chroma factory | no router/workflow creates a Chroma client |
| `embed_model` | `embeddings/` provider factory | document/query dimensions must match collection |
| `storage_context` | `create_storage_context` | no implicit default vector store; no request-path `persist()` |

## 4. Node mapping interface

**Owner:** `workflows/llamaindex_nodes.py`.

```python
class RagIngestionError(Exception): ...

def markdown_chunk_to_text_node(chunk: MarkdownChunk) -> TextNode:
    """Create exactly one TextNode from one MVP Markdown slice."""
```

Required mapping:

```python
TextNode(
    text=chunk.text,
    id_=chunk.chunk_id,
    metadata={
        "document_id": chunk.document_id,
        "chunk_index": chunk.chunk_index,
        "source_path": chunk.source_path,
        "content_hash": chunk.content_hash,
        "chunking_policy_version": chunk.chunking_policy_version,
    },
)
```

| Reject before creating `TextNode` | Reason |
| --- | --- |
| blank text, duplicate ID, or missing provenance | cannot trace/re-index safely |
| absolute/escaping source path | path disclosure and document-root bypass |
| secret/request/provider payload metadata | would enter Chroma/log/response paths |

**Forbidden:** `SimpleDirectoryReader`, `MarkdownReader`, `NodeParser`,
`IngestionPipeline`, or `VectorStoreIndex.from_documents()` in the AnyRAG
Markdown MVP path.

## 5. Index write interface

**Owner:** RAG ingestion workflow.

```python
def index_markdown_chunks(
    *,
    index: VectorStoreIndex,
    chunks: Sequence[MarkdownChunk],
) -> Sequence[IndexedChunk]:
    """Map MVP Markdown chunks, batch-insert, and return accepted identities."""
```

| Parameter | Contract |
| --- | --- |
| `index` | constructed by `create_vector_index`; never passed from API/Agent input |
| `chunks` | passed from the project chunker; no parsing or chunking happens here |
| return | one `IndexedChunk` for every successfully persisted `TextNode` |
| failure | raise `RagIngestionError` with safe document/chunk IDs; SQLite records retryable failure |

Allowed external call: `index.insert_nodes(nodes)` (or pinned-version equivalent).
Never claim a whole document succeeded after a partial Chroma/embedding failure.

## 6. Query and answer interface

**Owner:** RAG query workflow.

```python
class RagRetrievalError(Exception): ...
class RagSynthesisError(Exception): ...

async def answer_rag(
    *,
    index: VectorStoreIndex,
    dependencies: RagDependencies,
    question: str,
    options: QueryOptions,
) -> RagAnswer:
    """Retrieve, optional-rerank, synthesize, map response/source nodes to DTOs."""
```

| Input | Validation / ownership |
| --- | --- |
| `question` | non-empty API-validated text |
| `options.similarity_top_k` | explicit final-source count; it must not exceed configured reranking candidates |
| prompt template | selected from `prompts/`; workflow passes it to query-engine construction |
| `dependencies.llm` | factory-created LLM for response synthesis |

Allowed external calls, in this order:

```python
query_engine = index.as_query_engine(
    llm=dependencies.llm,
    similarity_top_k=rerank_candidate_top_k,
    node_postprocessors=[reranker_factory(options.similarity_top_k)],
    # approved prompt template / response-synthesis options
)
response = await query_engine.aquery(question)
```

The adapter maps `response.response` and `response.source_nodes` to `RagAnswer`.
For every request it retrieves M configured candidates, applies the injected
Cohere postprocessor to retain N requested nodes, then synthesizes. No match,
reranker transport failure, reranker service failure, provider failure,
vector-store failure, and synthesis failure are distinct typed outcomes; none
becomes a silent empty answer or vector-order fallback.

## 7. API and Agent interfaces

**API owner:** `api/`; **Agent owner:** `agents/` with LangChain.

```python
from pydantic import BaseModel, Field

class AskRagRequest(BaseModel):
    question: str = Field(min_length=1)
    similarity_top_k: int = Field(default=5, ge=1, le=50)

class AskRagResponse(BaseModel):
    answer: str
    sources: list[RagSource]

async def answer_with_rag_tool(
    question: str,
    *,
    similarity_top_k: int = 5,
) -> RagAnswer:
    """Only Agent-to-RAG interface; delegates to answer_rag()."""
```

| Boundary | Receives | Returns | Must not receive |
| --- | --- | --- | --- |
| FastAPI route → workflow | `AskRagRequest` | `RagAnswer` | Chroma client, `VectorStoreIndex`, provider key |
| workflow → FastAPI route | `RagAnswer` / typed error | `AskRagResponse` / safe HTTP error | raw `Response`, `NodeWithScore` |
| LangChain Agent → tool | question + bounded top-k | `RagAnswer` | index, storage context, provider client |

## 8. Dependency, observability, and test contracts

| Area | Contract |
| --- | --- |
| Packages | Pin `llama-index-core` plus only selected LLM, embedding, and Chroma integration packages. Do not install the meta package for convenience. |
| Logging | log correlation/document/chunk/collection/provider/count/duration only; never log secret, raw document, prompt, provider payload, or full LLM response. |
| Instrumentation | optional; configure once in composition. No LangSmith/Phoenix MVP integration. |
| Unit test doubles | fake `LLM`, `BaseEmbedding`, and `BasePydanticVectorStore`; no default network/paid calls. |
| Required tests | settings validation; node mapping; index partial failure; answer/source DTO mapping; no-match; provider failure; no global `Settings` mutation. |

## 9. Forbidden direct dependencies

```text
api/          ✗ llama_index.* construction, chromadb client, os.getenv
agents/       ✗ VectorStoreIndex, StorageContext, Chroma client
workflows/    ✗ os.getenv, load_dotenv, Settings mutation, source parsing/chunking
chunkers/     ✗ LlamaIndex NodeParser/IngestionPipeline
vector_store/ ✗ prompt construction and response synthesis
MVP            ✗ LangExtract structured extraction
```

## 10. Upstream references

- [Core / index / query](https://deepwiki.com/run-llama/llama_index/3-core-framework),
  [indices and query engines](https://deepwiki.com/run-llama/llama_index/3.1-indices-and-query-engines)
- [Storage](https://deepwiki.com/run-llama/llama_index/3.2-storage-system),
  [Settings](https://deepwiki.com/run-llama/llama_index/3.3-settings-and-configuration)
- [Nodes and ingestion](https://deepwiki.com/run-llama/llama_index/3.5-node-parsers-and-ingestion)
- [Vector store architecture](https://deepwiki.com/run-llama/llama_index/7.1-vector-store-architecture)
- [Embedding integrations](https://deepwiki.com/run-llama/llama_index/8-embedding-integrations)
