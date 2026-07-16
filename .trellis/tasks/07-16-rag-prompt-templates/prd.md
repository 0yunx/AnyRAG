# RAG prompt templates

## Goal

Introduce a project-owned LangChain prompt template for the stateless Agent.

## Confirmed Facts

- The user requires templates under the new `src/backend/prompt/` package.
- LlamaIndex currently owns RAG retrieval and answer synthesis;
  `LlamaIndexAnswerWorkflow` passes a query to `VectorStoreIndex`.
- LangChain currently owns only the stateless Agent and its system prompt.
- A LangChain `ChatPromptTemplate` is directly compatible with the Agent chat
  model, while LlamaIndex query synthesis expects its own prompt contract.

## Requirements

- Create the user-requested `src/backend/prompt/` package and use LangChain's
  built-in prompt object rather than hand-assembling prompt strings.
- Apply the template only to the LangChain Agent. Retain LlamaIndex-owned RAG
  answer-synthesis behavior unchanged.
- Preserve the existing requirement that the Agent calls its sole typed RAG
  tool and does not answer from general knowledge.
- Preserve RAG grounding, typed `RagAnswer`, and secret-safe logging.

## Acceptance Criteria

- [ ] `src/backend/prompt/` exports a LangChain `ChatPromptTemplate` used by
      the Agent factory instead of a hand-written system-prompt string.
- [ ] The Agent template preserves tool-first grounding and explicit no-match
      behavior.
- [ ] Tests prove the Agent is created with the template and existing offline
      grounding behavior remains intact.

## Out of Scope

- LlamaIndex RAG answer-synthesis templates and prompt conversion adapters.
- New API fields, prompt configuration, persistence, tracing, or logging.

## Notes

- Keep `prd.md` focused on requirements, constraints, and acceptance criteria.
- Lightweight tasks can remain PRD-only.
- For complex tasks, add `design.md` for technical design and `implement.md` for execution planning before `task.py start`.
