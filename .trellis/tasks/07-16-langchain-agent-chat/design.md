# LangChain Agent Chat MVP Design

## Scope

Add a stateless `POST /agent/chat` endpoint. It uses a LangChain Agent with
one tool, `answer_with_rag_tool`, to ground a response in the existing
LlamaIndex RAG workflow. `/rag/ask` remains the direct RAG surface.

## Ownership and boundaries

```text
FastAPI /agent/chat DTO
  -> AgentChatWorkflow
    -> LangChain Agent
      -> typed answer_with_rag_tool(question, top_k)
        -> LlamaIndex answer_rag(...)
          -> VectorStoreIndex / Chroma / configured LLM
```

- `composition.py` is the sole `.env` reader. It validates `LLM_BASE_URL`,
  `LLM_API_KEY`, and `LLM_MODEL`, constructs the LlamaIndex LLM, LangChain
  `ChatOpenAI`, the index, and application service graph.
- `workflows/` owns LlamaIndex query-engine construction and maps its response
  into `RagAnswer`. It does not import LangChain or environment APIs.
- `agents/` owns a narrow LangChain Agent factory and the one typed RAG tool.
  It cannot import a Chroma client, `VectorStoreIndex`, storage context, or
  provider configuration.
- `api/` validates HTTP DTOs, injects the workflow, maps typed errors, and
  exposes no framework/provider/storage object.

## Contracts

```python
@dataclass(frozen=True)
class LlmSettings:
    base_url: str
    api_key: str
    model: str

async def answer_rag(*, question: str, options: QueryOptions) -> RagAnswer: ...

async def answer_with_rag_tool(question: str, *, similarity_top_k: int = 5) -> RagAnswer: ...

async def chat_with_agent(*, question: str, similarity_top_k: int = 5) -> RagAnswer: ...
```

`AgentChatRequest` accepts a non-empty question (maximum 4,000 characters)
and bounded `similarity_top_k` (1–50). `AgentChatResponse` mirrors the safe
`RagAnswer` projection: `status`, `answer`, and bounded source citations.

## Grounding behavior

The system prompt requires the Agent to call the sole RAG tool before replying
and to use only tool-provided information. The tool serializes a safe
`RagAnswer`; the workflow retains its typed result and citations rather than
accepting source claims invented by the model. A `no_match` tool outcome is
returned as an explicit no-match response; the Agent has no general-knowledge
fallback.

The first version has no conversation ID, history, memory, streaming, or
additional tools. A future multi-tool Agent may be added behind this boundary.

## Dependencies and compatibility

- Add narrowly scoped LangChain packages: `langchain`, `langchain-openai`.
- Add the selected LlamaIndex OpenAI-compatible LLM integration package rather
  than a broad meta-package.
- Reuse OpenAI-compatible `.env` LLM keys for both LlamaIndex synthesis and
  LangChain Agent calls. The embedding model remains separate.
- Existing indexed documents and Chroma collection metadata stay compatible;
  no migration is required for stateless chat.

## Error behavior

| Condition | Domain/API result |
| --- | --- |
| invalid LLM settings | startup `RagConfigurationError` / no ready app |
| no indexed/relevant source | `200`, `status: "no_match"`, safe explanation, no sources |
| LLM/retrieval failure | typed retrieval/synthesis/agent unavailable error → `503` |
| malformed request | `422` standard safe error envelope |
| Agent does not call its required tool | typed agent-grounding failure → `503`; do not fabricate an answer |

## Testing and rollback

Tests inject fake RAG workflows and fake chat/Agent executors. They prove the
tool is the only Agent-to-RAG boundary, source citations remain from the typed
result, no-match cannot become a general answer, and default tests make no
network request. Rollback removes `/agent/chat` and its composition wiring;
the direct `/rag/ask` path and persisted indexes remain unchanged.
