# Backend Directory Structure

## MVP layout

The application belongs in src/backend; main.py is a temporary scaffold and must not accumulate application logic.

    src/backend/
    ├── api/           FastAPI app, routers, API schemas
    ├── loaders/       Locate/open source documents
    ├── parsers/       Format parsing (Markdown/TXT/PDF/CSV/XLSX/DOCX)
    ├── vision/        Isolated vision-LLM channel contracts and adapters
    ├── preprocess/    Pure text cleanup
    ├── chunkers/      Document-to-chunk transforms
    ├── embeddings/    Provider-neutral interface and adapters
    ├── vector_store/  Vector-store ports, Chroma/Qdrant adapters, migrations
    ├── cache/         Disposable cache ports, codecs, and Redis adapters
    ├── persistence/   SQLite metadata repositories and migrations
    ├── retrievers/    Retrieval strategies
    ├── rerankers/     Optional reranking adapters
    ├── prompt/        LangChain Agent prompt templates
    ├── loging/        Framework-neutral invocation record lifecycle and JSON sink
    ├── workflows/     LlamaIndex ingestion/query orchestration
    └── agents/        Optional LangChain agents/tools
    tests/backend/     Mirrors owning module

## Ownership

- api validates HTTP and maps results/errors; it does not call ChromaDB or provider SDKs directly.
- Loaders return raw sources; `parsers/` classifies Markdown structure,
  `preprocess/` performs pure offset-mapped cleanup, and `chunkers/` emits the
  completed `MarkdownChunk` contract.
- embeddings owns the OpenAI-compatible provider protocol and the BGE-M3
  adapter; do not add a vendor-specific SiliconFlow module.
- vision owns the isolated OpenAI-compatible image-understanding channel
  (`VISION_*` settings); it never shares clients or settings with the main
  LLM channel in extractors.
- Only `vector_store/` imports ChromaDB or Qdrant. Retrievers depend on the
  project port, not client objects. Only `cache/` imports Redis; parsers and
  retrievers consume project cache wrappers.
- persistence owns SQLite document/ingestion-attempt metadata; it never imports
  ChromaDB or an embedding provider.
- LlamaIndex belongs in workflows. LangChain imports belong in agents except
  `prompt/`, which owns reusable LangChain prompt objects and no Agent loop or
  provider client.
- `loging/` owns only framework-neutral record contracts and persistence.
  LangChain callback imports stay in `agents/`; LlamaIndex stage mapping stays
  in `workflows/`.

Use lowercase snake_case modules and PascalCase classes. Do not create empty directories solely to match this diagram. Replace this bootstrap layout with real paths after the first feature ships.
