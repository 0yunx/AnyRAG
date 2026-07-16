# LangChain agent chat MVP

## Goal

Expose a safe conversation capability where a LangChain Agent can call the
project's typed RAG answer tool without gaining direct access to LlamaIndex,
Chroma, SQLite, provider secrets, or arbitrary file paths.

## Confirmed Facts

- The project assigns RAG query/retrieval and answer synthesis to LlamaIndex;
  LangChain owns only Agents and tools.
- `docs/llamaindex-rag-design.md` already defines the intended boundary:
  `answer_rag_tool(question, top_k) -> RagAnswer`.
- The persistent Markdown indexing foundation, OpenAI-compatible embedding
  bridge, local Chroma collection, and SQLite metadata are implemented.
- Query/answer workflow, FastAPI application/routes, LangChain dependency, and
  Agent implementation do not yet exist.
- Runtime LLM configuration names already exist in the application contract:
  `LLM_BASE_URL`, `LLM_API_KEY`, and `LLM_MODEL`; only composition code may
  read `.env`.

## Requirements

- Add an OpenAI-compatible LangChain chat model through the composition
  boundary; secrets must not enter Agent prompts, tools, exceptions, or logs.
- Implement the typed LlamaIndex query workflow and expose it to LangChain as
  the only RAG tool available to the Agent.
- Expose a typed FastAPI chat endpoint that translates safe DTOs/errors and
  never exposes framework/provider/storage objects.
- Add `POST /agent/chat` for the LangChain Agent while retaining `/rag/ask` as
  the direct typed RAG endpoint.
- Keep the first chat MVP stateless: each request is one independent turn with
  no conversation ID, client-supplied history, or persisted chat memory.
- Ground every answer in the typed RAG result. When retrieval has no relevant
  source, return an explicit no-match result rather than using general LLM
  knowledge.
- Default tests use fakes and make no paid network requests.

## Acceptance Criteria

- [ ] A configured LangChain Agent answers a question by using the typed RAG
      tool; it cannot directly access Chroma or a LlamaIndex index.
- [ ] The chat API accepts a validated question and returns a safe answer plus
      source provenance when RAG finds relevant chunks.
- [ ] Invalid configuration, no-match, provider unavailability, and unsafe
      inputs produce typed, secret-safe failures.
- [ ] Unit tests cover tool invocation, query-to-answer mapping, API error
      mapping, and no-network defaults.

## Out of Scope

- Multi-agent orchestration, arbitrary tools, code execution, file-system
  access, streaming/SSE, authentication, reranking, client-supplied history,
  and persistent chat memory.

## Notes

- Keep `prd.md` focused on requirements, constraints, and acceptance criteria.
- Lightweight tasks can remain PRD-only.
- For complex tasks, add `design.md` for technical design and `implement.md` for execution planning before `task.py start`.
