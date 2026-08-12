# 执行计划：多模态文档知识入库

## 前置阅读（trellis-before-dev 必读）

- `.trellis/spec/backend/directory-structure.md`、`error-handling.md`
- `.trellis/spec/backend/unified-source-ingestion-guidelines.md`（Parser/诊断/发布契约）
- `.trellis/spec/backend/database-guidelines.md`（迁移纪律）
- `.trellis/spec/backend/api-guidelines.md`（路由/DTO/错误映射）
- `.trellis/spec/backend/embedding-storage-guidelines.md`（发布协调）
- `docs/application-configuration-design.md`（.env 键纪律）
- `.trellis/spec/backend/quality-guidelines.md`（测试门槛）

## 里程碑与顺序

### M1 依赖与格式策略（rollback 点：uv.lock + document_source.py 单文件）

- [ ] `uv add openpyxl python-docx`
- [ ] `loaders/document_source.py`：新增 TXT/XLSX/DOCX policy + 媒体类型 +
  ZIP 魔数校验分支；更新 `UnsupportedDocumentTypeError` 文案
- [ ] 单元测试：policy 校验、魔数、大小上限、422 语义
- 验证：`pytest tests -k document_source -q && ruff check && mypy`

### M2 TXT / XLSX / DOCX Parser（rollback 点：三个新文件 + registry 注册行）

- [ ] `parsers/txt_parser.py` + 测试（分段、换行归一、BOM、空文件）
- [ ] `parsers/xlsx_parser.py` + 测试（多 sheet、data_only、行列上限、空 sheet 跳过、
  行号溯源、`logical_key` 规则）
- [ ] `parsers/docx_parser.py` + 测试（标题层级、表格结构化/text_only、段落顺序；
  图片部分在 M4 接入）
- [ ] `composition.py` 注册三个 Parser（vision 参数默认 None）
- 验证：`pytest tests/parsers -q && ruff check && mypy`

### M3 视觉通道（rollback 点：新包 vision/ + 配置块）

- [ ] `vision/contracts.py`（ImageDescriber + 错误类型）
- [ ] `vision/openai_compatible.py`（同步客户端、超时/错误分类、data URI 组装）
- [ ] `composition.py`：`VisionSettings` + 环境解析 + 校验（enabled 时必填项）
- [ ] `.env.example` 新增 VISION_* 段（含 Grok https://api.x.ai/v1 示例）
- [ ] `docs/application-configuration-design.md` 增补配置说明
- 验证：`pytest tests -k vision -q && mypy`

### M4 PDF/DOCX 图片理解接入（rollback 点：pdf_parser.py、docx_parser.py、documents.py 诊断白名单）

- [ ] `core/documents.py`：`PARSE_DIAGNOSTIC_CODES` 增加
  `VISION_DESCRIBE_FAILED`、`VISION_IMAGE_SKIPPED`
- [ ] `pdf_parser.py`：describer 注入、扫描页渲染、失败降级、预算跳过、
  结果块按页序；describer=None 旧行为逐字保持
- [ ] `docx_parser.py`：内嵌图片按文档顺序接入视觉转写
- [ ] `composition.py`：enabled 时构造 describer 并注入 PdfParser/DocxParser
- 测试：fake describer 三态；旧行为回归（OCR_REQUIRED/OCR_SKIPPED_PAGE 不变）
- 验证：`pytest tests/parsers -q && ruff check && mypy`

### M5 异步入库运行时（rollback 点：迁移 + ingestion_runtime.py + 组装）

- [ ] 迁移 `20260802_ingestion_jobs.py`（含 downgrade）
- [ ] `AsyncGraphRepository` 队列方法（enqueue/claim/complete/fail/requeue_stale）
- [ ] `workflows/ingestion_runtime.py` IngestionCoordinator
- [ ] `DocumentLibrary.upload` 入队；lifespan 接线；启动 stale 恢复
- [ ] API/集成测试：上传→自动收敛 indexed；parse 失败→failed+错误码；
  重复上传同名仍 409；重启恢复
- 验证：`pytest tests -q && ruff check && mypy`

### M6 前端适配（rollback 点：documents feature 两文件）

- [ ] api client Content-Type 映射 + accept 扩展
- [ ] 列表条件轮询（存在 uploaded/indexing 时 refetchInterval）
- [ ] 组件测试更新
- 验证：frontend `pnpm vitest run && pnpm tsc --noEmit`（按 package.json 脚本）

### M7 收敛

- [ ] 全量：`pytest`、`ruff check`、`mypy`、前端测试
- [ ] 人工验收 AC1–AC8
- [ ] `trellis-check` 质量门 → spec 更新（unified-source-ingestion、配置设计文档）→ commit

## 风险文件

| 文件 | 风险 | 缓解 |
| --- | --- | --- |
| `parsers/pdf_parser.py` | 改动现有格式行为 | describer=None 路径逐字回归测试先行 |
| `core/documents.py` | 诊断白名单影响持久化 | 只增不改；迁移测试验证存取 |
| `composition.py` | 组装回归 | 启动冒烟测试 + settings 校验测试 |
| `api/app.py` | 上传语义变化 | 201 保持；422 矩阵不动；OpenAPI extra 增补新媒体类型 |

## 验证命令汇总

```powershell
pytest -q
ruff check src tests
mypy
cd src/frontend; pnpm vitest run; pnpm tsc --noEmit
```

## 注意事项

- 默认测试必须全离线：视觉调用一律注入 fake，禁止真实网络。
- 不批量删除文件；迁移 downgrade 用 alembic 标准流程。
- 每个里程碑完成后跑该里程碑验证命令，红了先修再往下走。
