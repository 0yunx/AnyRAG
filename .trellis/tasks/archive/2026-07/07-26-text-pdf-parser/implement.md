# PDF 与 CSV 格式扩展实施清单

## Preconditions

- [x] 用户已于 2026-07-26 审核并批准本任务 `prd.md`、`design.md` 与 `implement.md`。
- [x] 前置任务 `07-24-unified-parser-core` 完成原子发布、活动代际检索、reindex 切换、Markdown 专用生产边界移除和全量质量门。
- [x] 只有完成规划审核后才运行 `task.py start`。
- [x] Phase 2 开始前加载 `trellis-before-dev`，重读 backend/frontend 相关规范。
- [x] 使用 inline 模式；不配置 implement/check 子代理 JSONL。

## Ordered Implementation

### 1. Characterization and Dependency Gate

- [x] 运行统一解析核心的完整离线质量门，确认生产 composition、详情、直接/图 Publisher、检索与 reindex 已使用共享来源链路。*（2026-07-26：Ruff、mypy、368 passed / 3 skipped、前端 typecheck 与 41 tests 全通过。）*
- [x] 搜索并记录所有仍限制 `.md` / `text/markdown` / 2 MiB 的生产边界；先写失败测试，不直接散点替换。
- [x] 建立非敏感 PDF/CSV 夹具生成脚本或小型固定夹具，并记录许可证/来源；禁止提交真实私人文档。
- [x] 捕获 Markdown、代表性 PDF 与 CSV 的准备/索引性能基线。

Rollback point: 此阶段只增加测试/夹具与任务记录，不注册新格式。

### 2. License and Dependency

- [x] 添加 AGPL-3.0 `LICENSE`。
- [x] 添加第三方声明，记录 PyMuPDF 仓库、版本范围与 AGPL-3.0/商业许可边界。
- [x] 在 `pyproject.toml` 增加 `pymupdf>=1.28,<1.29`，更新 `uv.lock`，验证 Python 3.13 与 Windows 安装。
- [x] 增加依赖导入/版本测试；默认测试不得访问网络。

Rollback point: 在生产注册前可移除单个依赖声明与新许可证文件；不得批量删除。

### 3. Domain and Provenance Contracts

- [x] 为 `SourceSpan` 增加一行起算 `row_number` 与显式 `offset_basis`，保持 Markdown 既有投影不变。
- [x] 增加 `ParseDiagnostic` 与 allowlisted code/severity/location 不变量。
- [x] 将有序 diagnostics 加入 `ParsedDocument` / `PreparedSourceSnapshot`，验证来源所有权、顺序和位置。
- [x] 扩展 Chunk/TextNode 的 page/row span 确定性标量序列化，不让诊断或第三方 metadata 进入向量 metadata。
- [x] 为 Markdown 旧数据/旧构造器提供最小兼容默认值，并用黄金测试证明 ID、文本、offset 与 metadata 不回退。

Primary files:

- `src/backend/core/documents.py`
- `src/backend/workflows/source_ingestion.py`
- `src/backend/workflows/llamaindex_nodes.py`
- `tests/backend/core/test_documents.py`

### 4. Diagnostics Persistence

- [x] 新增 additive Alembic revision：`source_generation_diagnostics`，不修改或删除旧表。
- [x] 添加 SQLAlchemy 模型及 stage/read ports；字段仅含 workspace、generation、index、code、severity、安全定位、页/行和时间。
- [x] 在 `publish_source_generation` 的 fenced transaction 中通过 active source generation 切换诊断可见性。
- [x] Tombstone、失败、取消、租约丢失和崩溃不得覆盖旧活动诊断。
- [x] 增加 migration upgrade/downgrade/re-upgrade、workspace isolation、排序和 crash matrix 测试。

High-risk files:

- `src/backend/persistence/models.py`
- `src/backend/persistence/graph_repository.py`
- `migrations/versions/`
- `tests/backend/persistence/`
- `tests/backend/recovery/`

Rollback point: 禁用读写新表即可回退；迁移保持可逆且不删除来源/向量数据。

### 5. Format-Neutral Source Library

- [x] 用显式 policy table 统一 `.md`、`.pdf`、`.csv` 的扩展名、媒体类型和字节限制。
- [x] 将路径验证、bounded binary read、临时文件原子替换、列表和显式单文件删除从 Markdown 专用 loader 中抽到格式无关来源模块。
- [x] Markdown 继续严格 UTF-8/2 MiB；PDF 验证 header/open；CSV 严格 UTF-8/BOM 和结构验证。
- [x] API 声明媒体类型与扩展/内容冲突时返回稳定错误；不做 Parser fallback。
- [x] 证明 workspace 隔离、安全路径、冲突、单文件删除和失败临时文件清理。

Likely files:

- `src/backend/loaders/source_file.py`
- new `src/backend/loaders/document_source.py`
- `src/backend/workflows/document_library.py`
- `tests/backend/loaders/`

### 6. CSV Parser

- [x] 先写 RED 测试：Registry selector、UTF-8/BOM、四种 delimiter、歧义、表头、列宽、空值/空行、quoted newline 和限制。
- [x] 实现标准库 `csv` Parser；一文件一 `ParsedDocument`、一数据行一 table `TextBlock`。
- [x] 生成稳定 `row_number`、parsed-text offset map、Block/content identity 和文件名标题。
- [x] 生成确定性 `列名: 值` faithful/Embedding 文本，并保留精确单行 `TableData`。
- [x] 空数据集（仅合法表头）产生一个零 Block 文档；缺失表头失败。
- [x] 验证 20 MiB、100,000 行、256 列、64 KiB cell 上限前后值。

Primary files:

- new `src/backend/parsers/csv_parser.py`
- `src/backend/parsers/contracts.py`
- `src/backend/parsers/registry.py`
- new `tests/backend/parsers/test_csv_parser.py`

### 7. PDF Parser

- [x] 先写 RED 测试：Registry selector、多页顺序、标题、图片+文本、纯扫描、空白、密码、损坏和限制。
- [x] 实现 PyMuPDF in-memory/context-managed open；第三方对象不跨 Parser 边界。
- [x] 基于排序 text blocks 生成 page-numbered prose Blocks 和 parsed-text offsets。
- [x] 使用 `find_tables()` 生成可靠 structured table；实现 bbox 去重和 text-only fallback。
- [x] 对混合 PDF 生成 `OCR_SKIPPED_PAGE` / `EMPTY_PAGE_SKIPPED`；纯扫描、全空、密码、损坏使用独立错误。
- [x] 验证 50 MiB、500 页、20 MiB extracted-text 上限前后值。
- [x] 加入含内嵌图片但有文本的夹具，证明不提取图片且不打乱文字。

Primary files:

- new `src/backend/parsers/pdf_parser.py`
- new `tests/backend/parsers/test_pdf_parser.py`
- `tests/backend/fixtures/pdf/`

### 8. Shared Block Chunking

- [x] 在保持 Markdown 黄金等价的前提下，为 PDF/CSV 启用通用 ordered-Block packing。
- [x] 完整 Block 贪心装箱；仅单 Block 超限时 token-window；所有 Chunk 保留贡献 Block 与 page/row spans。
- [x] 表格与 prose 区域不重复；跨页/跨行 Chunk 的 span 顺序稳定。
- [x] 将格式/策略版本加入 chunk policy identity，确保语义变化触发 rebuild。
- [x] 加入 PDF/CSV Chunk ID、token ceiling、TextNode metadata 与 retrieval span 测试。

Primary files:

- `src/backend/chunkers/document_chunker.py`
- `src/backend/workflows/llamaindex_nodes.py`
- `tests/backend/chunkers/test_document_chunker.py`

Rollback point: Registry 未注册前，Markdown compatibility strategy 仍可独立运行。

### 9. Composition and Publication Wiring

- [x] 在 composition 显式注册 Markdown/PDF/CSV 三个 Parser，冲突在启动时失败。
- [x] 让详情、直接索引和图索引消费同一 `PreparedSourceSnapshot`，不得按格式 reload/reparse/rechunk。
- [x] stage diagnostics 与文档/Chunk 后再写向量；readback 全部成功后一次发布 pointers/version/diagnostics。
- [x] source no-op identity 包含 Parser/chunk/storage 版本；诊断变化不得单独制造不一致活动状态。
- [x] 删除和 reindex 继续 source-scoped，保持现有 document_id API 投影。
- [x] 三格式 spy tests 证明 prepare 每请求一次，两个 Publisher 使用同一实例。

High-risk files:

- `src/backend/composition.py`
- `src/backend/workflows/source_ingestion.py`
- `src/backend/workflows/document_indexing.py`
- `src/backend/workflows/graph_indexing.py`
- `src/backend/workflows/document_library.py`

### 10. API Contract

- [x] 上传 endpoint 接受三种 canonical Content-Type 与 raw body，保持 `X-File-Name` 和标准错误 envelope。
- [x] `DocumentSummary` 增加 `media_type` / `has_warnings`；详情增加 diagnostics 与安全 page/row provenance。
- [x] 映射所有 PDF/CSV known errors 到 422，冲突 409，不可用 503；日志只写安全标识/计数。
- [x] 保持 Markdown 字段、DELETE 204 空 body、legacy aliases 和 API-only 404 边界。
- [x] 更新 OpenAPI/API 契约测试，禁止 router 导入 PyMuPDF、csv 解析、SQL 或 Chroma。

Primary files:

- `src/backend/api/app.py`
- `tests/backend/api/`
- `docs/fastapi-api-design.md`

### 11. Frontend Workflow

- [x] Zod schema/client 同步增加 `media_type`、warning summary、diagnostics 与 provenance。
- [x] upload 根据 allowlisted extension 设置 canonical Content-Type；未知扩展在请求前给出安全提示。
- [x] 文件选择器接受 `.md,.pdf,.csv`，文案改为格式无关。
- [x] 列表显示格式和紧凑警告状态；详情先显示警告代码/页码，再显示真实 chunks。
- [x] 保持 TanStack Query 失效范围、加载/错误/空状态、键盘焦点和删除可发现性。
- [x] Testing Library + axe 覆盖三格式上传、警告、失败和详情；Playwright/浏览器截图验证 1440x900 与约 390x844 无重叠/溢出。

Primary files:

- `src/frontend/src/api/schemas.ts`
- `src/frontend/src/api/client.ts`
- `src/frontend/src/features/documents/DocumentPage.tsx`
- corresponding tests/styles

### 12. Evaluation, Compatibility and Documentation

- [x] 增加非敏感 PDF/CSV retrieval evaluation cases，gold 使用 page/row source spans，不依赖 exact Chunk ID。
- [x] 对比 Markdown baseline，证明清洗、Chunk、TextNode、API 和检索行为不回退。
- [x] 记录 PDF/CSV 支持、限制、错误、AGPL/PyMuPDF 许可和 OCR/图片后续边界。
- [x] 通过 `trellis-update-spec` 更新格式无关 ingestion、API、数据库与前端契约。
- [x] 运行 `trellis-check`，修复后重复全量门禁。

## Validation Commands

```powershell
uv sync --locked
uv run ruff check src tests
uv run mypy
uv run pytest
uv run alembic heads
$env:PYTHONPATH="src"
uv run python -m backend.evaluation run --fixture --dataset evals/datasets/rag-v1.jsonl
uv run python -m backend.evaluation perf --ingest-p95 20 --retrieval-p95 10 --baseline .trellis/tasks/archive/2026-07/07-24-unified-parser-core/perf-baseline.json --output .trellis/tasks/07-26-text-pdf-parser/perf-results.json
pnpm --dir src/frontend install --frozen-lockfile
pnpm --dir src/frontend format:check
pnpm --dir src/frontend lint
pnpm --dir src/frontend typecheck
pnpm --dir src/frontend test --run
pnpm --dir src/frontend build
```

Migration tests use only temporary SQLite databases. Default tests must not load `.env`, provider credentials, OCR, LlamaParse or network resources.

## Review Gates

- [x] Unified-parser core dependency gate passes before any production PDF/CSV registration.
- [x] Domain/provenance/diagnostic tests pass before persistence or Publisher wiring.
- [x] PDF/CSV Parser contract and limit tests pass before composition registration.
- [x] Markdown golden parity passes after every shared Chunker/metadata change.
- [x] Source crash matrix proves pointer/version/diagnostic atomicity before API enablement.
- [x] API/Zod/frontend tests pass together before UI completion is claimed.
- [x] Full backend/frontend/evaluation gate and `trellis-check` pass before commit.
- [x] No batch file/directory deletion command is used.
