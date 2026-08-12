# 多模态文档知识入库：解析/OCR 与异步切块

## Goal

为 AnyRAG 增加多模态文档知识入库能力：

1. 新增 XLSX / Word(.docx) / TXT 三种入库格式（现有 Markdown/PDF/CSV 逻辑不变）；
2. 通过独立的视觉 LLM 通道（OpenAI 兼容，如 Grok）解析 PDF 扫描页和 Word 内嵌图片，
   转成文本进入现有 BGE-M3 文本向量管线；
3. 文档上传后自动异步执行完整入库管线（parse → chunk → embed → 发布），
   不再依赖手动触发索引。

## Background / Confirmed Facts

- 现有格式策略表：`src/backend/loaders/document_source.py` 的 `DOCUMENT_FORMAT_POLICIES`
  （.md 2MiB / .pdf 50MiB / .csv 20MiB）。
- Parser 注册表 `src/backend/parsers/registry.py` 按 `(media_type, extension)` 选择器解析，
  新格式 = 新 policy + 新 Parser，纯增量。
- 生产组装在 `src/backend/composition.py:807`：`ParserRegistry((MarkdownParser(), PdfParser(), CsvParser()))`。
- PDF Parser 当前 text-first：纯扫描件抛 `OCR_REQUIRED`，混合页记 `OCR_SKIPPED_PAGE` 警告。
- 上传接口 `POST /api/documents`（api/app.py:1850）同步写文件；索引靠手动
  `POST /api/documents/{id}/index` 或 reindex job。
- 已有异步基建参照：`workflows/reindex_runtime.py` 的进程内 asyncio 协调器 +
  SQLite claim/fencing 模式；`AsyncGraphRepository` 的 source generation 发布管线。
- 诊断体系：`ParseDiagnostic` 代码白名单在 `core/documents.py:PARSE_DIAGNOSTIC_CODES`，
  持久化于 `source_generation_diagnostics`，经 active generation 指针可见。
- 非 Markdown 格式切块用 `document-block-v1` 整块贪心打包策略（`chunkers/document_chunker.py`）。
- 前端文档页已有 `uploaded/indexing/indexed/failed` 状态显示与手动索引按钮。
- Parser 结果缓存（Redis, `parser-cache-v1`）按 content hash 缓存——视觉结果随之缓存，
  降低重复调用成本。
- 视觉/多模态相关依赖目前均未引入（无 openpyxl、python-docx）。

## Decisions（用户已确认）

- **D1 图片理解走视觉 LLM**，OpenAI 兼容 API，不绑定供应商（如 Grok）。
- **D2 上传后自动跑完整管线**：parse → chunk → embed → 向量/图谱发布；响应码保持 201，
  返回体带处理中状态；手动 `/index` 端点保留用于失败重试与重建索引。
- **D3 Word 只支持 .docx**；旧 .doc 上传返回不支持错误。
- **D4 不做独立图片文件上传**；图片只来自 PDF / DOCX 文档内部。
- **D5 异步载体为进程内 asyncio 后台协调器**（同构 reindex runtime），SQLite 作队列与
  崩溃恢复依据，不引入 Redis 队列/独立 worker。
- **D6 XLSX 取单元格缓存值**（openpyxl `data_only=True`），不计算公式、不改变内容逻辑；
  无缓存值的公式单元格取公式文本；多 sheet 全部入库，每个 sheet 独立成逻辑文档。
- **D7 视觉失败降级 + 警告**：单张图片理解失败 → 占位文本 + 诊断警告，文档仍可
  `indexed`（`has_warnings=true`）；视觉未配置时 PDF 维持现有 `OCR_REQUIRED` /
  `OCR_SKIPPED_PAGE` 行为。成本保护：单文档图片数上限（默认 50）、图片字节上限、
  调用并发上限，均可 `.env` 配置。
- **D8 视觉 LLM 使用独立 API 通道**：独立 `VISION_*` 配置组（base_url/api_key/model），
  不与主 `LLM_*` 混用；`.env.example` 新增视觉调用示例。

## Requirements

### R1 新格式：TXT
- `.txt` / `text/plain`，UTF-8（含 BOM），2 MiB 上限，CRLF/CR 归一为 LF（同 Markdown 语义）。
- 空行分段生成 prose 块；走 `document-block-v1` 切块。

### R2 新格式：XLSX
- `.xlsx` / `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`，20 MiB 上限，
  ZIP(`PK\x03\x04`) 魔数校验。
- openpyxl 只读模式 + `data_only=True`；每个非空 sheet 产出一个逻辑文档
  （`logical_key = 文件名#sheet名`），行级 table 块 + 一行号溯源（同 CSV 模式）。
- 限制对齐 CSV：单 sheet 100k 行 / 256 列 / 64KiB 单元格，超限抛稳定错误码。

### R3 新格式：DOCX
- `.docx` / `application/vnd.openxmlformats-officedocument.wordprocessingml.document`，
  50 MiB 上限，ZIP 魔数校验。
- python-docx：段落 → prose 块（Heading 样式进 `heading_path`），表格 → table 块
  （`TableData`，无法结构化时 `text_only`），内嵌图片按文档顺序进入视觉理解（R4）。

### R4 多模态图片理解（视觉 LLM）
- 新 `VISION_*` 配置组 + 独立 OpenAI 兼容客户端通道（与主 LLM 通道隔离）。
- PDF：配置了视觉后，纯扫描页渲染为图片送视觉模型转写为文本块（带页码溯源）；
  不再抛 `OCR_REQUIRED`；未配置时保持现状行为。
- DOCX：内嵌图片抽取后送视觉模型，转写文本按文档顺序插入。
- 图片理解结果替换为文本块进入统一切块/嵌入管线；原始图片不入库、不向量化。
- 失败降级（D7）：占位文本 `[图片理解失败]` + `VISION_DESCRIBE_FAILED` 诊断；
  超预算图片跳过 + `VISION_IMAGE_SKIPPED` 诊断；新增诊断代码进白名单并持久化。
- 成本保护：`VISION_MAX_IMAGES_PER_SOURCE`（默认 50）、`VISION_MAX_IMAGE_BYTES`、
  `VISION_CONCURRENCY`（默认 2）、`VISION_TIMEOUT_SECONDS`（默认 60）。

### R5 上传异步入库管线
- 新 `ingestion_jobs` 表（alembic 迁移）作持久队列：
  pending → processing → done/failed，含 claim fencing、attempt 计数、错误码。
- 新 `workflows/ingestion_runtime.py` 协调器（同构 `ReindexCoordinator`）：
  应用内 asyncio loop claim 任务，parse/chunk 在 `to_thread` 执行，随后走现有
  `source_indexer` 发布管线；启动时将中断的 processing 任务重置为 pending（崩溃恢复）。
- `POST /api/documents`：同步校验（名称/媒体类型/大小/魔数，422 语义不变）→
  原子写文件 → 入队 → 201 返回摘要（含处理中状态）。
- 手动 `POST /api/documents/{id}/index` 保留；与自动管线共享状态记录，重复索引遵循
  现有 unchanged 短路逻辑。
- 文档列表/详情反映处理中与失败状态（复用现有 `indexing/failed` 状态语义）。

### R6 前端适配
- 上传入口接受 `.md,.pdf,.csv,.xlsx,.docx,.txt`，按扩展名设置正确 Content-Type。
- 存在处理中文档时轮询文档列表直至收敛。

### R7 配置与文档
- `.env.example` 新增 `VISION_*` 示例（含 Grok `https://api.x.ai/v1` 示例注释）。
- `docs/application-configuration-design.md` 增补视觉通道与异步入库配置说明。

## Out of Scope

- 独立图片文件（png/jpg 等）直接上传入库。
- 旧版 `.doc`、`.xls`、`.pptx`、`.ppt` 支持。
- 本地 OCR 引擎（PaddleOCR/RapidOCR 等）；图像描述策略接口保留扩展点。
- 多模态向量模型（图片直接向量化）；图片只经文本转写进入文本向量。
- Redis 任务队列 / 独立 worker 进程 / 水平扩展。
- 图片原件的存储与预览 UI。

## Acceptance Criteria

- [x] AC1：上传 TXT/XLSX/DOCX 文件后，无需手动操作，文档状态自动从处理中收敛为
  `indexed`（或失败时 `failed` + 稳定错误码），可检索到内容。
- [x] AC2：多 sheet XLSX 每个非空 sheet 的内容均可检索，检索结果带 sheet 与行号溯源；
  公式单元格按缓存值入库。
- [x] AC3：配置视觉通道后，纯扫描 PDF 不再报 `OCR_REQUIRED`，扫描页转写文本可检索，
  溯源保留页码；未配置视觉时现状行为（OCR_REQUIRED / OCR_SKIPPED_PAGE）逐字不变。
- [x] AC4：视觉调用失败/超时/超预算时文档仍 `indexed` 且 `has_warnings=true`，
  诊断包含 `VISION_DESCRIBE_FAILED` / `VISION_IMAGE_SKIPPED`，详情接口可见。
- [x] AC5：上传接口对非法媒体类型、超大小、坏魔数仍同步返回 422，且不落盘、不入队。
- [x] AC6：服务重启后，重启前处于 processing 的任务自动恢复执行，不产生重复索引
  （现有 unchanged/claim fencing 语义保证）。
- [x] AC7：现有 Markdown/PDF/CSV 全量测试（含 golden parity）不改动断言即通过。
- [x] AC8：默认测试全离线（视觉调用全部注入 fake）；`pytest`、`ruff`、`mypy`、
  前端 `vitest`/`tsc` 全绿。

## Open Questions

（无阻塞问题；访谈已收敛）
