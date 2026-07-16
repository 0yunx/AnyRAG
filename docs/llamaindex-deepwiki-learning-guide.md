# LlamaIndex DeepWiki 全章节学习导读

> 证据基线：DeepWiki 对 `run-llama/llama_index` 的索引，提交
> `7fd33e`，索引日期 2026-07-06。

这是一份学习地图，不是上游文档的复制品。它按 DeepWiki 的完整导航树整理
LlamaIndex 的设计动机、核心对象和接口位置，并明确区分“LlamaIndex 提供的能力”
与“AnyRAG MVP 是否采用”。项目可执行规则见
[LlamaIndex RAG Design](./llamaindex-rag-design.md)。

## 如何阅读

建议先读第 1–3 章建立框架模型，再读第 6–8 章理解可替换集成，随后回到第 4–5
章理解为什么 Agent 与事件工作流被单独划分。每个页面条目包含：上游的设计重点、
关键对象和 AnyRAG 状态。

状态含义：**采用** = MVP 使用；**受控采用** = 只通过项目适配层使用；
**后续可选** = 不进入 MVP，但保留设计价值；**不采用** = 由其他项目层负责。

## 1. 总览：一套 core + integration 的数据框架

- [Overview](https://deepwiki.com/run-llama/llama_index/1-overview)：从
  `Document`/`Node` 到 Index、Retriever、Query Engine、Response 的总数据流；
  `Settings` 是全局默认配置，集成包实现 provider 细节。**AnyRAG：采用 RAG 核心，
  但不用全局 Settings 作为运行时配置。**

学习要点：LlamaIndex 的价值不是单个向量库，而是将数据表示、索引、检索、LLM 和
外部实现之间用稳定抽象连接起来。

## 2. 架构、包与数据流

- [Architecture](https://deepwiki.com/run-llama/llama_index/2-architecture)：三层设计：
  `llama-index-core` 基础抽象、integration packages 具体实现、indices/query engines
  应用组合。**AnyRAG：采用这种“core interface + provider adapter”思想。**
- [Package Structure](https://deepwiki.com/run-llama/llama_index/2.1-package-structure)：
  meta package 是快速开始包；core 与各 integration 独立版本；`llama_index.core`
  表示抽象，非 core 命名空间表示具体集成。**AnyRAG：受控采用；安装 core + 所选集成，
  不依赖大而全的 meta package。**
- [Integration Ecosystem](https://deepwiki.com/run-llama/llama_index/2.2-integration-ecosystem)：
  以 `llama-index-{category}-{provider}` 命名，将 LLM、embedding、vector store、
  reader、callback 分包。**AnyRAG：受控采用；项目适配层隔离 package 选择。**
- [Data Flow Pipeline](https://deepwiki.com/run-llama/llama_index/2.3-data-flow-pipeline)：
  上游标准链路是 Reader → Document → NodeParser/Transform → Index/Store →
  Retriever → Synthesizer → Response。**AnyRAG：采用后半段；前半段改为项目自己的
  loader/parser/preprocess/chunker → `TextNode`。**

学习要点：框架默认链路不是项目边界。集成框架前先决定哪一段数据流由项目掌控。

## 3. Core Framework：索引、存储、设置、摄取与评估

- [Core Framework](https://deepwiki.com/run-llama/llama_index/3-core-framework)：解释
  schema、index、storage、settings、workflow 等 core 导出对象。**AnyRAG：采用
  `TextNode`、`VectorStoreIndex`、`StorageContext`、query engine。**
- [Indices and Query Engines](https://deepwiki.com/run-llama/llama_index/3.1-indices-and-query-engines)：
  `BaseIndex` 统一构建流程；`VectorStoreIndex` 负责 embedding 与 vector store 协作；
  retriever 返回节点，synthesizer 产生 Response。**AnyRAG：采用 `VectorStoreIndex`、
  retriever、query engine、response synthesis；不采用 tree/summary/graph index。**
- [Storage System](https://deepwiki.com/run-llama/llama_index/3.2-storage-system)：
  `StorageContext` 汇聚 document/index/vector/chat store；KV/document/index store
  解决节点和索引结构持久化。**AnyRAG：受控采用 Chroma vector store；SQLite 是业务
  元数据真相来源，不启用隐式本地 persist。**
- [Settings and Configuration](https://deepwiki.com/run-llama/llama_index/3.3-settings-and-configuration)：
  `Settings` 全局持有 LLM、embedding、tokenizer、node parser、callbacks，局部参数可覆盖。
  **AnyRAG：不采用运行时全局 mutation；使用 dotenv + `os.getenv()` 的 composition
  factory 显式注入依赖。**
- [Finetuning System](https://deepwiki.com/run-llama/llama_index/3.4-finetuning-system)：
  数据集生成、embedding/LLM 微调引擎，以及 Hit Rate、MRR、Precision、Recall、NDCG
  等评估。**AnyRAG：后续可选；MVP 暂不微调或评估，但可复用指标设计。**
- [Node Parsers and Ingestion](https://deepwiki.com/run-llama/llama_index/3.5-node-parsers-and-ingestion)：
  `Document`、`BaseNode`、关系/metadata/hash；NodeParser、TransformComponent、
  `IngestionPipeline`、cache 和 docstore 去重。**AnyRAG：不采用其解析/切块 pipeline；
  采用 `TextNode` 的稳定 ID、metadata、关系和去重思想。**

学习要点：`VectorStoreIndex` 不是数据库，而是把 Node、embedding、storage 与查询接口
组织起来的索引编排器。

## 4. Workflow System：事件驱动编排

- [Workflow System](https://deepwiki.com/run-llama/llama_index/4-workflow-system)：
  Workflow、Event、Context、Handler 构成异步事件引擎。**AnyRAG：后续可选。**
- [Workflow Fundamentals](https://deepwiki.com/run-llama/llama_index/4.1-workflow-fundamentals)：
  `Workflow` 子类用 `@step` 声明输入/输出 Event，`Context` 保存跨 step 可变状态。
  **AnyRAG：后续可选。**
- [Event-Driven Architecture](https://deepwiki.com/run-llama/llama_index/4.2-event-driven-architecture)：
  `StartEvent`、自定义 Event、`StopEvent` 由 handler 根据类型路由，支持松耦合并发。
  **AnyRAG：后续可选；普通 RAG 请求不需要先引入。**
- [Advanced Workflow Features](https://deepwiki.com/run-llama/llama_index/4.3-advanced-workflow-features)：
  streaming、retry policy、checkpoint、serializer、ServiceManager、timeout。
  **AnyRAG：后续可选；当出现长任务、可恢复编排或事件流需要时再设计。**
- [MCP and Protocol Integrations](https://deepwiki.com/run-llama/llama_index/4.4-mcp-and-protocol-integrations)：
  将 MCP/协议服务接入 workflow 与工具系统。**AnyRAG：后续可选。**

学习要点：Workflow 是事件编排框架，不等同于 `VectorStoreIndex` 的普通 RAG 查询链路。

## 5. Agent System：基于 Workflow 的自主执行

- [Agent System](https://deepwiki.com/run-llama/llama_index/5-agent-system)：
  `BaseWorkflowAgent` 在 workflow 上叠加工具、memory、state 和 reasoning。**AnyRAG：
  不采用；LangChain 负责 Agent。**
- [Agent Architecture](https://deepwiki.com/run-llama/llama_index/5.1-agent-architecture)：
  agent 通过 `take_step`、`handle_tool_call_results`、`finalize` 实现循环。**AnyRAG：
  不采用，但可学习 Agent 生命周期。**
- [Agent Types](https://deepwiki.com/run-llama/llama_index/5.2-agent-types)：
  FunctionAgent、ReActAgent、CodeActAgent 对应 native tool call、ReAct、代码执行。
  **AnyRAG：不采用。**
- [Multi-Agent Orchestration](https://deepwiki.com/run-llama/llama_index/5.3-multi-agent-orchestration)：
  AgentWorkflow 管理 agent registry、root agent、handoff、共享 state 与 memory。
  **AnyRAG：不采用。**
- [Memory and State Management](https://deepwiki.com/run-llama/llama_index/5.4-memory-and-state-management)：
  `BaseMemory`、短期聊天缓冲、向量记忆、事实记忆。**AnyRAG：不采用；Agent 记忆设计
  以后由 LangChain 层单独决定。**

学习要点：AnyRAG 让 LangChain Agent 调用一个 typed RAG tool，获得 `RagAnswer`，而
不是把 Index、Chroma client 或 LlamaIndex Response 暴露给 Agent。

## 6. LLM Integrations：统一消息与 provider 适配

- [LLM Integrations](https://deepwiki.com/run-llama/llama_index/6-llm-integrations)：
  `BaseLLM`/`LLM`/`FunctionCallingLLM` 抽象聊天、补全、stream、structured output 与工具。
  **AnyRAG：受控采用；用于 RAG answer synthesis。**
- [LLM Integration Architecture](https://deepwiki.com/run-llama/llama_index/6.1-llm-integration-architecture)：
  core message/types 与 provider conversion 的分层。**AnyRAG：采用接口/适配器边界。**
- [OpenAI Integration](https://deepwiki.com/run-llama/llama_index/6.2-openai-integration)：
  `OpenAI`、`OpenAIResponses`、重试、tokenizer、structured/tool/multimodal 支持。
  **AnyRAG：MVP 可选 provider，通过 factory 注入。**
- [Anthropic Integration](https://deepwiki.com/run-llama/llama_index/6.3-anthropic-integration)：
  Claude 的 function calling、cache、thinking、MCP 与多部署模式。**AnyRAG：后续可选。**
- [AWS Bedrock Integration](https://deepwiki.com/run-llama/llama_index/6.4-aws-bedrock-integration)：
  `BedrockConverse`、guardrail、profile、tool/cache/thinking/multimodal。**AnyRAG：后续可选。**
- [Google GenAI Integration](https://deepwiki.com/run-llama/llama_index/6.5-google-genai-integration)：
  GoogleGenAI LLM/embedding/voice，支持 AI Studio 与 Vertex。**AnyRAG：后续可选。**
- [Ollama Integration](https://deepwiki.com/run-llama/llama_index/6.6-ollama-integration)：
  本地模型、chat、tool、structured output、embedding。**AnyRAG：后续可选，本地部署时可接入。**
- [Content Blocks and Messages](https://deepwiki.com/run-llama/llama_index/6.7-content-blocks-and-messages)：
  `ChatMessage` + Text/Image/Audio/Document/Thinking/ToolCall 等 block 的 provider-neutral
  模型。**AnyRAG：RAG MVP 采用文本回答；多模态后续可选。**
- [Tool Calling Patterns](https://deepwiki.com/run-llama/llama_index/6.8-tool-calling-patterns)：
  `BaseTool`、`FunctionTool`、`QueryEngineTool`、ToolCallBlock 和 provider schema 转换。
  **AnyRAG：LlamaIndex RAG 不承担 Agent tool loop；LangChain 层可包装 typed RAG tool。**
- [Additional LLM Integrations](https://deepwiki.com/run-llama/llama_index/6.9-additional-llm-integrations)：
  Mistral、NVIDIA 等仍复用 core 抽象。**AnyRAG：后续可选。**

## 7. Vector Store Integrations：同一查询合同，不同存储特性

- [Vector Store Integrations](https://deepwiki.com/run-llama/llama_index/7-vector-store-integrations)：
  所有实现遵循 `BasePydanticVectorStore` 的 add/query/delete/metadata filter 合同，
  支持 dense、sparse、hybrid、MMR 等模式。**AnyRAG：采用合同；MVP 固定 Chroma。**
- [Vector Store Architecture](https://deepwiki.com/run-llama/llama_index/7.1-vector-store-architecture)：
  `VectorStoreQuery`、`VectorStoreQueryResult`、`MetadataFilters` 与 sync/async CRUD。
  **AnyRAG：采用；封装在 `vector_store/`，工作流不直接创建 client。**
- [Milvus Integration](https://deepwiki.com/run-llama/llama_index/7.2-milvus-integration)：
  Milvus Lite/自部署/Zilliz、dense+sparse、hybrid、filter 和 collection lifecycle。
  **AnyRAG：后续可选。**
- [PostgreSQL Integration](https://deepwiki.com/run-llama/llama_index/7.3-postgresql-integration)：
  pgvector、动态表、HNSW/GIN、JSONB、hybrid search。**AnyRAG：后续可选；不等同当前 SQLite。**
- [Qdrant Integration](https://deepwiki.com/run-llama/llama_index/7.4-qdrant-integration)：
  named dense/sparse vectors、hybrid fusion、payload index、shard、sync/async。**AnyRAG：
  计划中的 Chroma 后替换候选。**
- [Azure AI Search Integration](https://deepwiki.com/run-llama/llama_index/7.5-azure-ai-search-integration)：
  HNSW/exhaustive KNN、compression、semantic hybrid、OData filter、index lifecycle。
  **AnyRAG：后续可选。**
- [Additional Vector Stores](https://deepwiki.com/run-llama/llama_index/7.6-additional-vector-stores)：
  Chroma、Pinecone、Weaviate、Elasticsearch、MongoDB Atlas、OpenSearch、LanceDB 的比较。
  **AnyRAG：采用 Chroma；其余后续可选。**

## 8. Embedding Integrations：向量生成的抽象

- [Embedding Integrations](https://deepwiki.com/run-llama/llama_index/8-embedding-integrations)：
  `BaseEmbedding` 定义 text/query/batch 的 sync/async 接口，并支持 cache 和 callback；
  各 provider 或本地模型在集成包中实现。**AnyRAG：采用接口，`embeddings/` 选择并由
  composition factory 注入；MVP 允许 API provider。**

学习要点：必须保持文档与查询 embedding 维度/模型兼容；更换模型意味着 collection
兼容性与重建索引决策，而不是单纯改环境变量。

## 9. Data Connectors：从外部资源转为 Document

- [Data Connectors](https://deepwiki.com/run-llama/llama_index/9-data-connectors)：
  BaseReader、SimpleDirectoryReader 与 100+ reader 将各种源转为 `Document`。
  **AnyRAG：不采用 MVP 入口；项目 loaders/parsers 负责。**
- [File and Document Readers](https://deepwiki.com/run-llama/llama_index/9.1-file-and-document-readers)：
  目录扫描、扩展名分派、PDF/DOCX/PPTX/Markdown reader、递归与远端 filesystem。
  **AnyRAG：不采用当前 Markdown MVP 的解析入口；未来格式支持可参考。**
- [Web and Cloud Readers](https://deepwiki.com/run-llama/llama_index/9.2-web-and-cloud-readers)：
  web crawl、Google/Microsoft/GitHub/Confluence 等 connector。**AnyRAG：后续可选。**

## 10. Knowledge Graph System：关系检索的另一条路线

- [Knowledge Graph System](https://deepwiki.com/run-llama/llama_index/10-knowledge-graph-system)：
  从文本抽取实体/关系，结合 graph store、vector 与 text-to-query 检索。**AnyRAG：不采用 MVP。**
- [Property Graph Index](https://deepwiki.com/run-llama/llama_index/10.1-property-graph-index)：
  LPG 的 EntityNode/ChunkNode/Relation、schema/dynamic extractor、vector/Cypher retriever。
  **AnyRAG：后续可选。**
- [Graph Store Integrations](https://deepwiki.com/run-llama/llama_index/10.2-graph-store-integrations)：
  GraphStore/PropertyGraphStore、Neo4j、Nebula、FalkorDB 等。**AnyRAG：后续可选。**

## 11. Observability and Instrumentation：框架内部追踪

- [Observability and Instrumentation](https://deepwiki.com/run-llama/llama_index/11-observability-and-instrumentation)：
  instrumentation engine 与 external provider integrations 的双层结构。**AnyRAG：MVP 不接外部服务。**
- [Instrumentation Framework](https://deepwiki.com/run-llama/llama_index/11.1-instrumentation-framework)：
  `Dispatcher`、BaseEvent、BaseSpanHandler、BaseEventHandler、ContextVar、`@span`。
  **AnyRAG：后续可选；应用日志仍是 MVP 基线。**
- [Observability Integrations](https://deepwiki.com/run-llama/llama_index/11.2-observability-integrations)：
  OTel、Langfuse、Phoenix 等将内部 span/event 转为平台数据。**AnyRAG：不采用 MVP。**

## 12. LlamaPacks and Datasets：复用方案与 RAG 评估

- [LlamaPacks and Datasets](https://deepwiki.com/run-llama/llama_index/12-llamapacks-and-datasets)：
  full-stack packs 与 golden dataset/evaluator 的关系。**AnyRAG：Packs 不采用 MVP；dataset
  思路后续可采用。**
- [LlamaPacks](https://deepwiki.com/run-llama/llama_index/12.1-llamapacks)：
  RAPTOR、RecursiveRetriever 等封装复杂策略的可下载模板。**AnyRAG：不直接引入，避免
  偷渡其默认 reader/index/config。**
- [LlamaDatasets](https://deepwiki.com/run-llama/llama_index/12.2-llamadatasets)：
  `LabelledRagDataset`、RagEvaluatorPack、BatchEvalRunner、faithfulness/relevancy 与
  retrieval metrics。**AnyRAG：后续可选；MVP 暂不评估。**

## 13. Development：上游如何保证 300+ 包的质量

- [Development](https://deepwiki.com/run-llama/llama_index/13-development)：
  monorepo、uv、llama-dev、GitHub Actions、pre-commit。**AnyRAG：参考其质量门槛，
  不复制其 monorepo tooling。**
- [Testing System](https://deepwiki.com/run-llama/llama_index/13.1-testing-system)：
  pytest、selective/parallel test、coverage、版本矩阵、mock 外部系统。**AnyRAG：采用
  pytest 与 mock 外部 LLM/vector DB 的原则。**
- [Release Process](https://deepwiki.com/run-llama/llama_index/13.2-release-process)：
  core/meta/integration 的依赖顺序、version/changelog/release PR 自动化。**AnyRAG：
  参考依赖锁定与变更记录；MVP 不需要完整发布流水线。**
- [Documentation System](https://deepwiki.com/run-llama/llama_index/13.3-documentation-system)：
  Markdown/MDX、MkDocs API reference、notebook conversion、文档同步。**AnyRAG：采用
  “文档与接口/源码同步”的原则。**

## 14. Glossary：统一讨论语言

- [Glossary](https://deepwiki.com/run-llama/llama_index/14-glossary)：定义 Document、
  Node、Index、RAG、Workflow、Step、Event、Agent 等术语。**AnyRAG：采用术语，
  但边界以本项目设计文档为准。**

### AnyRAG 最小术语表

| 术语 | AnyRAG 中的准确含义 |
| --- | --- |
| MarkdownChunk | MVP 原始 Markdown 切片契约；只切片，不清洗或结构化提取。 |
| CleanChunk | 后续清洗/规范化/结构化提取阶段的未来契约；MVP 不创建。 |
| TextNode | 从一个 MarkdownChunk 映射出的 LlamaIndex 原子索引/检索单位。 |
| VectorStoreIndex | 将 TextNode、embedding 与 Chroma vector store 组织为可检索索引。 |
| StorageContext | 显式持有本次索引使用的 Chroma integration；不是默认持久化目录。 |
| RAG workflow | 构建/写入/查询 index，并以 query engine + synthesizer 生成带来源的答案。 |
| LangChain Agent | 项目的 Agent 层；只能调用 typed RAG tool，不能直接控制 index 或 Chroma。 |

## 最终学习路径

1. 先用第 2–3 章建立抽象、节点、索引、存储和查询模型。
2. 用第 6–8 章理解“接口稳定、provider 可换”的实现方式。
3. 用第 9–11 章判断何时需要扩展数据源、图谱和观测。
4. 用第 4–5、12–13 章理解复杂编排、Agent、评估和工程化在什么阶段才值得引入。
5. 回到 [AnyRAG RAG Design](./llamaindex-rag-design.md)，查看本项目实际选择的
   接口、参数、数据流和禁止事项。
