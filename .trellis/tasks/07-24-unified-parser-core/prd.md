# 统一解析核心与 Markdown 兼容迁移

## Goal

建立格式无关的文档解析核心，并把现有 Markdown 摄取、切块、直接向量索引和图索引迁移到一条共享链路，使后续文本型 PDF 只需增加来源验证、Parser 和必要的块转换策略，无需复制索引工作流。

## Background

- 当前 `MarkdownDocument` 同时承担来源快照、已解析正文和逻辑文档身份，阶段边界不清晰。
- 当前 `MarkdownChunk` 被文档详情、LlamaIndex 节点映射、直接索引、图索引和持久化共同依赖，格式专用类型已经穿透整个摄取链路。
- 现有 Markdown 已具备确定性清洗与切块、真实 tokenizer 上限、标题路径与原文偏移、稳定 chunk/node ID、workspace 隔离、内容/策略幂等、代际发布、失败重试和图抽取。这些行为是迁移基线，不是重写目标。
- 当前图索引有经过崩溃矩阵验证的 generation、lease、pointer 和 GC 机制；旧同步直接索引仍采用先删旧向量再写新向量，不能满足来源快照原子发布。
- SQL 的文档、代际和 Chunk 记录仍以单个 Markdown 来源为中心，无法表达一个来源产生多个逻辑文档以及来源级版本/游标提交。

## Requirements

### R1. 统一领域链路

- 权威链路必须是 `SourceFile -> ParsedDocument[] -> TextBlock[] -> Chunk[] -> LlamaIndex TextNode[]`。
- 核心类型必须由项目拥有、不可变、强类型且不依赖 LlamaIndex。
- `SourceFile` 只表示一个安全、不可变的文件来源快照；`ParsedDocument` 表示逻辑文档；`TextBlock` 表示可追溯内容块；`Chunk` 表示完成清洗、切分和 token 校验后的索引单位。
- 来源定位、页码、标题路径、表格和 Parser 身份使用显式字段或值类型，核心模型不得接受任意 metadata 字典。

### R2. Parser Protocol 与 Registry

- 所有 Parser 实现同一个 Protocol，接收一个 `SourceFile` 并返回有序的 `tuple[ParsedDocument, ...]`。
- 每个 Parser 必须声明四个字段：`parser_id: str`、`parser_version: str`、`supported_media_types: tuple[str, ...]`、`supported_extensions: tuple[str, ...]`。Registry 用规范化后的 `(media_type, extension)` 精确选择器去重；同选择器重复注册视为冲突错误。
- 一个来源允许产生零到多个逻辑文档；Parser 不得访问数据库、向量库、索引 Publisher 或同步游标。
- Registry 根据规范化媒体类型和扩展名确定性选择 Parser。重复注册、匹配冲突、无匹配和非法 Parser 声明必须产生稳定错误，禁止静默切换 Parser。
- Markdown 是首个生产 Parser；本任务不实现第二种生产格式。

### R3. ParsedDocument、TextBlock 与表格

- `ParsedDocument` 必须包含稳定逻辑身份、来源引用、Parser 身份、可选标题和有序 `TextBlock`。
- Markdown 的 `ParsedDocument.title` 取文档顺序第一个 H1 的文本；无 H1 时为 None。YAML front matter 不作为标题来源（见 R6）。
- `TextBlock` 必须无损表达 Markdown 当前使用的正文、标题层级、代码、列表、引用、HTML、表格和原文定位。
- 表格始终保留忠实、可检索文本；仅在可靠解析时附加有序表头、数据行和单元格。无法可靠结构化时必须显式标记为 text-only，不得猜测单元格或丢弃文本。
- “可靠解析”判定采用严格 GFM 规则：首行及所有数据行均以 `|` 分隔且单元格数一致、第二行为分隔线行（`---|:--|` 等）、且无转义管道符 `\|` 或内联语法干扰。任一条件不满足即降级为 text_only，忠实文本不丢失。
- 独立表格结构不得改变用于 Embedding 的文本。

### R4. 单一准备入口

- Registry 解析、Parser 调用、全量领域校验和切块只在一个准备入口执行一次，并生成不可变 `PreparedSourceSnapshot`。
- 文档详情、直接向量 Publisher 和图索引 Publisher 必须消费这条共享准备链路，Publisher 内不得再次读取来源、解析或切块。
- 直接索引与图索引必须消费同一组 `ParsedDocument` 和 `Chunk`；LlamaIndex Adapter 只负责验证和标量序列化，不得解析、清洗或重新切块。

### R5. 来源级原子发布

- 发布锁和提交边界是 `workspace_id + source_id`，而不是单个逻辑文档。
- 本地文件来源的同步游标即 `source_version = content_hash`；本任务不新增独立的同步游标字段。`source_version` 必须在来源代际提交事务内持久化，提交前失败、租约丢失或进程崩溃不得越过未成功发布的版本。
- 并发边界：同一 `workspace_id + source_id` 的并发上传必须串行化（后到者等待或失败，不得交叉写替代际）；不同 `source_id` 的并发上传允许并行。
- 一个来源快照的所有逻辑文档必须整体进入 `PREPARING -> VECTOR_WRITTEN -> COMMITTED`。只有全部解析、校验、切块、持久化、向量写入和回读成功后，才能在一个 SQL 事务中切换活动来源代际并提交来源版本/同步游标。
- 提交前失败、取消、租约丢失或进程崩溃必须保留旧活动代际和游标；失败代际可恢复为 `FAILED`，暂存向量由现有可恢复 GC 清理。
- Parser 返回零个逻辑文档表示有效的空来源快照，并原子移除该来源旧的逻辑文档。空 Markdown 与此不同：它仍返回一个有效逻辑文档，只是没有可索引 TextBlock/Chunk。
- 直接索引不得先删除旧向量。新节点在来源代际提交前不可检索；检索结果必须经 SQL 活动代际/指针校验，旧物理向量在提交后才进入 GC。

### R6. Markdown 行为兼容

- 迁移复用现有 Markdown 扫描、清洗、结构识别、tokenizer 和切块算法，不顺带改变其语义。
- 现有 Markdown 不对 YAML front matter 做特殊解析（若有则按当前清洗规则作为正文处理）；迁移保持现状，黄金回归语料必须包含含 front matter 的样本以锁定该行为。
- 相同 workspace、来源、原始字节、Parser/切块策略和 Embedding 身份必须产生确定性的 document/chunk/node 身份。
- 固定回归语料上的清洗文本、Chunk 文本与顺序、边界、token 数、标题路径、原文偏移、Embedding 文本和现有 Chunk ID 必须等价。
- 既有空文档、标题-only 文档、上传、详情、更新、删除、重建、失败重试和代际发布行为必须继续工作。

### R7. 持久化与安全映射

- SQL 必须显式保存来源身份/版本、Parser 身份、来源代际、逻辑文档、Chunk、来源区间和必要的表格状态；文件页码可为空但语义必须明确。
- 强类型领域值映射到 SQLite、LlamaIndex/Chroma 和 API DTO 时必须可追踪。向量 metadata 只能包含存储支持的标量或确定性序列化值。
- 任何映射、错误或日志都不得泄漏绝对路径、原始文档内容或任意敏感 metadata。

### R8. 错误语义

- 错误至少区分来源验证、Registry、Parser、领域校验、Chunk 和 Publisher/存储阶段。
- 现有 Markdown API 的安全错误映射保持兼容；未知错误不得伪装为空结果或 unchanged。
- 未来 OCR 或托管 Parser 的降级必须由显式策略决定，不能由 Registry 在失败后静默换实现。

### R9. 迁移与外部兼容

- 使用加法数据库迁移增加来源级结构，旧表和旧向量集合在本任务中保留。
- 进入维护窗口后，以 `migration:unified-parser-v1` 复用现有 claim token、重试和 reindex worker，按来源执行一次可恢复的全量 Markdown 重建；全量验证通过后才启用统一读取路径，运行期不做新旧索引双读或双写。
- 重建由独立的 ingestion/node/vector schema version 升级触发。没有语义变化的 Markdown 清洗、结构和切块策略版本不得伪造升级；现有 Markdown document ID、Chunk ID 和内容身份保持等价。
- “全量验证通过”的客观判据（必须全部满足）：(a) 所有迁移项状态为 committed；(b) 来源/文档/Chunk 计数与迁移前完全一致；(c) Markdown 黄金回归全部通过；(d) 无 FAILED 代际。迁移期间必须暴露 per-source 状态、进度计数和失败列表，供运维定位失败来源。
- 当前 Markdown 仍是一源一文档。列表、详情、上传、删除、重建、检索来源和管理页面的请求/响应保持不变；reindex API 继续接受 `document_id`，内部解析为一对一的 `source_id`。
- reindex API 的多文档来源扩展（同一 `source_id` 产生多个逻辑文档时的 API 语义）明确列入 Out of Scope，留给产生多逻辑文档的后续子任务（如数据库连接器）处理；本任务锁定一对一。

## Constraints

- 本任务不实现 PDF、CSV、数据库、LlamaParse、OCR、独立图片或多模态解析。
- 不新增解析预览、多格式上传或多文档来源管理 API，也不增加前端页面。
- 不替换向量库、Embedding、Reranker、图抽取器或检索算法。
- 不引入全局 LlamaIndex Settings、LlamaIndex Reader、NodeParser 或 IngestionPipeline。
- 保持现有单文件安全路径与 workspace 隔离约束，并遵守项目禁止批量删除文件/目录的规则。
- 不删除旧数据库结构或旧向量集合；清理由后续独立任务完成。
- 性能采用相对不退化基线：黄金语料上单文档摄取墙钟 P95 不得退化超过 20%，检索 P95 不得退化超过 10%；不设绝对阈值以避免环境敏感误报。
- 本任务状态保持 `planning`，直到 PRD、设计和实施清单经用户审核并明确批准启动。

## Acceptance Criteria

- [ ] 所有 Parser 通过同一 Protocol 和 Registry 调用，并返回同一种有序 `ParsedDocument` 序列。
- [ ] 每个 Parser 声明 `parser_id` / `parser_version` / `supported_media_types` / `supported_extensions`，Registry 用 `(media_type, extension)` 选择器去重并能检测重复注册冲突。
- [ ] `source_version = content_hash` 在来源代际提交事务内持久化，提交前失败、租约丢失或进程崩溃不越过未提交数据；并发上传同一 `source_id` 串行化、不同 `source_id` 可并行的行为有测试覆盖。
- [ ] Markdown 黄金回归覆盖含 front matter 的样本并锁定其当前清洗行为；`title` 取首个 H1、无则 None 的语义有断言。
- [ ] 黄金语料上单文档摄取 P95 退化不超过 20%、检索 P95 退化不超过 10%。
- [ ] 迁移“全量验证通过”由四项客观判据机器判定（全部 committed / 计数一致 / 黄金回归通过 / 无 FAILED），并暴露 per-source 进度与失败列表。
- [ ] Registry 冲突、重复注册、无匹配、解析失败、非法领域值和非法来源 metadata 都有确定性错误测试。
- [ ] Markdown 从来源读取到 TextNode 的每一阶段职责单一，并且文档详情、直接索引和图索引不再导入或要求 Markdown 专用文档/Chunk 类型。
- [ ] 调用计数测试证明一个请求只准备一次来源快照，两个 Publisher 消费同一个 `PreparedSourceSnapshot`。
- [ ] Markdown 黄金回归逐字段证明清洗文本、Chunk 文本/顺序/ID、token 数、标题路径、原文偏移、策略版本和 TextNode metadata 等价。
- [ ] Markdown 表格保留忠实文本；可靠表格提供结构化单元格，不可靠表格显式降级为 text-only 且内容不丢失。
- [ ] 双逻辑文档来源的失败注入和进程崩溃矩阵证明检索可见状态只能是全旧或全新，游标只在完整提交后推进。
- [ ] 零文档来源、空 Markdown、标题-only Markdown、零 Chunk 和新快照移除旧逻辑文档均有互不混淆的测试。
- [ ] 直接索引不再先删后写；暂存或陈旧向量被 SQL 活动代际校验排除，提交后才进入 GC。
- [ ] Alembic 从 `20260721_markdown_chunk_metadata` 升级成功，可恢复重建能够续跑，旧表/旧集合保留且新旧架构版本物理隔离。
- [ ] 现有 Markdown API、前端 schema 和文档管理行为回归通过，且不会泄漏绝对路径、原文或任意 metadata。
- [ ] `ruff`、`mypy`、离线 pytest、Alembic、离线检索评估及前端 lint/typecheck/test/build 全部通过；默认测试不访问网络。
- [ ] 下一个文本型 PDF 子任务无需复制文档详情、直接索引、图索引、节点写入、重建、删除或来源代际发布工作流。

## Out of Scope

- 第二种格式的生产实现及其用户界面。
- OCR 质量判定、表格视觉还原和多模态描述。
- 数据库连接器轮询、业务实体粒度、外部版本获取及同步游标持久化实现。
- 旧表、旧集合和迁移兼容代码的最终清理。
- reindex API 在多逻辑文档来源场景下的扩展语义（留给产生多逻辑文档的后续子任务）。

## Notes

- 父任务：`../07-24-unified-document-parsing`。
- 本任务是父路线中的首个独立交付；文本型 PDF 是通过后紧随其后的子任务。
