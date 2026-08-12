# 技术设计：多模态文档知识入库

## 架构总览

三个互相独立、可分别验证的子能力，共享同一组装边界（composition.py）：

```
上传 ──► 同步校验+落盘(不变) ──► ingestion_jobs 入队 ──► IngestionCoordinator
                                                          │ claim (fencing)
                                                          ▼
                              to_thread: IngestionService.prepare
                              (Parser 内同步调用 VisionDescriber)
                                                          ▼
                              source_indexer(snapshot) 现有发布管线
                              (embed → 向量/图谱发布 → 状态记录)
```

## 边界与分层

### 1. 视觉通道（新包 `src/backend/vision/`）

- `contracts.py`：`ImageDescriber` Protocol（同步方法
  `describe(*, image_bytes: bytes, mime_type: str, hint: str) -> str`）。
  Parser 在 `asyncio.to_thread` 工作线程中运行，同步接口避免在 Parser 内嵌套事件循环。
- `openai_compatible.py`：`OpenAICompatibleVisionDescriber`，用 openai 同步客户端，
  messages = [system 提示, user(image_url=data URI + hint 文本)]；
  超时/限流/5xx → 抛 `VisionTemporaryError`；4xx/空内容 → `VisionPermanentError`。
- 与 `extractors/openai_compatible.py` 的主 LLM 通道完全隔离：独立 settings、独立
  client 实例、独立错误类型（D8）。

### 2. 配置（composition.py + .env.example + docs/application-configuration-design.md）

```python
@dataclass(frozen=True)
class VisionSettings:
    enabled: bool            # VISION_ENABLED，默认 false
    base_url: str            # VISION_BASE_URL（enabled=true 时必填）
    api_key: str             # VISION_API_KEY（enabled=true 时必填）
    model: str               # VISION_MODEL（enabled=true 时必填）
    timeout_seconds: int     # VISION_TIMEOUT_SECONDS，默认 60
    max_images_per_source: int  # VISION_MAX_IMAGES_PER_SOURCE，默认 50
    max_image_bytes: int     # VISION_MAX_IMAGE_BYTES，默认 4 MiB
    concurrency: int         # VISION_CONCURRENCY，默认 2
```

`enabled=false` 时 describer 为 None，PDF/DOCX 行为与现状逐字一致（D7 兼容承诺）。

### 3. 新格式 Parser（`src/backend/parsers/`）

| Parser | ID / Version | 选择器 | 产出 |
| --- | --- | --- | --- |
| `txt_parser.py` | `txt` / `txt-v1` | (text/plain, .txt) | 空行分段 prose 块 |
| `xlsx_parser.py` | `openpyxl-xlsx` / `openpyxl-<ver>-v1` | (vnd...spreadsheetml.sheet, .xlsx) | 每非空 sheet 一个 ParsedDocument，行级 table 块 |
| `docx_parser.py` | `python-docx` / `python-docx-<ver>-v1` | (vnd...wordprocessingml.document, .docx) | prose/table 块 + 图片转写 prose 块 |

- 三者都复用 `document-block-v1` 切块策略，不新增 chunker。
- XLSX：`logical_key = f"{file_name}#{sheet_name}"`，document_id 在 workspace 种子上
  追加 sheet 名（与 `derive_document_id` 同族，新增 `derive_sheet_document_id`）；
  `row_number` 溯源为 sheet 内物理行号。
- DOCX：Heading N 样式 → `heading_path`；表格保守结构化（列宽不一致 → `text_only`）；
  图片按 `document.xml` 顺序抽取，转写文本作为 prose 块插入对应位置，块文本前缀
  `[图片] ` 以便检索与人读区分。
- `source_boundaries` 不变量遵守：`len == 1 + sum(block.text)`，单调不减。

### 4. PDF 视觉扩展（改动 `pdf_parser.py`，不新增 Parser）

- 构造参数新增 `image_describer: ImageDescriber | None = None`、`vision_budget: int`。
- 纯扫描页：PyMuPDF 渲染 PNG（上限 DPI/字节，超 `VISION_MAX_IMAGE_BYTES` 直接走
  跳过诊断）→ describer.describe → prose 块（page_number 溯源）。
- 混合页中的大图片块：同样送视觉（页内顺序保持在文本块之后）。
- 失败矩阵：
  | 条件 | 结果 |
  | --- | --- |
  | describer=None | 现状：`OCR_REQUIRED` / `OCR_SKIPPED_PAGE` 逐字不变 |
  | describe 抛错 | 占位文本 `[图片理解失败]` + `VISION_DESCRIBE_FAILED` 诊断，继续 |
  | 超 max_images_per_source | 余下图片跳过 + `VISION_IMAGE_SKIPPED` 诊断（每页一条） |
- `PARSE_DIAGNOSTIC_CODES` 增加：`VISION_DESCRIBE_FAILED`、`VISION_IMAGE_SKIPPED`。
- 并发：Parser 内部用 `ThreadPoolExecutor(vision_concurrency)` 仅并行图片调用，
  输出块按页/文档顺序重排，保证确定性。

### 5. 异步入库运行时

- **迁移** `migrations/versions/20260802_ingestion_jobs.py`：
  `ingestion_jobs(job_id TEXT PK, workspace_id TEXT, file_name TEXT, status TEXT
  CHECK(pending|processing|done|failed), error_code TEXT NULL, attempt_count INTEGER,
  claim_token TEXT NULL, claimed_at TEXT NULL, created_at TEXT, updated_at TEXT)`，
  索引 `(status, created_at)`；同一 (workspace_id, file_name) 仅一条非终态记录
  （部分唯一索引）。
- **仓储**：`AsyncGraphRepository` 增加 `enqueue_ingestion` / `claim_ingestion_jobs` /
  `complete_ingestion` / `fail_ingestion` / `requeue_stale_ingestions`，fencing 语义
  复刻 reindex claim。
- **协调器** `workflows/ingestion_runtime.py` `IngestionCoordinator`：
  `start()/aclose()/run_once()` 同构 `ReindexCoordinator`；单个任务体：
  ```python
  snapshot = await asyncio.to_thread(ingestion.prepare, file_name)
  await source_indexer(snapshot, ...)   # 现有发布管线，含 unchanged 短路
  ```
  失败 → `fail_ingestion(error_code=稳定码)`；DocumentParseError 用其 `.code`。
- **组装/lifespan**：composition 建协调器并注入 DocumentLibrary；app lifespan
  `start()`/`aclose()`（与 reindex 协调器同一生命周期位置）。
- **上传流程**：`DocumentLibrary.upload` 校验+落盘后调用 `enqueue_ingestion`，
  返回摘要 `status` 由仓储记录推导（无记录时 "uploaded"，协调器跑起来后自然流转
  indexing→indexed/failed，前端语义零新增）。
- **崩溃恢复**：lifespan 启动时 `requeue_stale_ingestions`（status=processing →
  pending，claim_token 清空），幂等由发布管线 unchanged/lease 语义保证（AC6）。

### 6. 前端（`src/frontend/src/features/documents/` + api client）

- 上传 accept 与 Content-Type 映射表加 xlsx/docx/txt；
- 文档列表在任一记录为 uploaded/indexing 时启用 `refetchInterval`（如 3s），
  全部收敛后停止轮询；
- 状态文案复用现有「索引中/已索引/失败」。

## 数据流契约

- 唯一权威准备链不变：`SourceFile → ParsedDocument[] → TextBlock[] → Chunk[] →
  TextNode[]`；视觉转写只改变 TextBlock 的文本来源，不引入新核心类型。
- 诊断随 source generation  staged，经 active 指针可见；失败/未提交代际不泄露警告。
- 图片字节不跨层：只在 Parser 进程内存活，不落盘、不入向量、不进 chunk 文本
  （转写文本才进）。

## 兼容与回滚

- `VISION_ENABLED=false`（默认）时，PDF/CSV/Markdown 行为逐字不变；golden parity 不动。
- 新格式未上传过时系统无感知；回滚 = 回滚代码 + 忽略 `ingestion_jobs` 表
  （迁移可 downgrade 删表）。
- 解析失败历史：新格式 Parser 注册前进去了文件会因 RegistryError 在手动索引时
  报错——上传校验已拦截，不会产生这种文件。

## 主要权衡

- **Parser 内同步视觉调用**：牺牲一点理论纯度，保住 Parser 协议与缓存/发布管线零改动；
  线程池并发上限保护 provider。
- **进程内队列**：单机 MVP 够用；恢复靠 SQLite 状态而非消息持久化，与 reindex 一致。
- **每 sheet 一个逻辑文档**：检索粒度更准，sheet 名进 logical_key 可溯源；代价是
  大 workbook 文档数膨胀，用行/列上限对冲。

## 测试策略

- 纯单元：TXT/XLSX/DOCX Parser（内存生成 fixture：openpyxl/python-docx 即时构造），
  覆盖空文件、多 sheet、公式缓存值、合并单元格、超行列上限、坏 ZIP。
- PDF 视觉：fake describer（成功/抛错/超预算三态），断言块顺序、诊断代码、
  describer=None 时旧行为逐字不变。
- 异步运行时：内存 SQLite + run_once，覆盖成功、parse 失败、publish 失败、
  stale 恢复、重复入队去重。
- API：上传 202→201 语义、422 矩阵、列表状态轮询字段。
- 前端：accept 映射与轮询开关的组件测试。
- 全量：`pytest`（默认全离线）、`ruff check`、`mypy`、前端 `vitest run` + `tsc`。
