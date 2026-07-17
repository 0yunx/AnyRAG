# 正式前端调试台实施计划

## 1. Backend read/write foundations

- [x] 扩展 SQLite repository 的列表、详情和单文档删除能力，并添加 repository 测试；现有 schema 足够，无需空迁移。
- [x] 建立文档应用服务，复用现有 loader、chunker、index workflow 和 vector store port，实现安全上传、详情、重索引与单文件删除。
- [x] 添加阶段计时与 invocation reader/projection，集中验证未知 JSON、聚合 trace，并映射安全错误名称。
- [x] 为文档和 trace 能力扩充 `AppServices`，保持 FastAPI route 不构造基础设施客户端。

## 2. HTTP contracts

- [x] 增加 `/api/documents`、`/api/traces`、`/api/rag/ask` 和 `/api/agent/chat` DTO/路由；保留旧查询路径。
- [x] 统一请求 ID、标准错误 envelope、文件大小/UTF-8/名称校验和敏感字段过滤。
- [x] 测试覆盖现有查询行为、单文件 repository 删除、坏日志、失败 trace 和敏感信息不泄漏。

## 3. Frontend foundation

- [x] 在 `src/frontend` 建立独立 Vite + React + Tailwind v4 应用，移除所有 Figma Make 插件和假设。
- [x] 固定核心解析版本并生成 pnpm lock；配置 React Router、TanStack Query、Zod、lucide-react。
- [x] 配置 ESLint、oxfmt、TypeScript、Vitest、Testing Library 和 axe 的可复现脚本。
- [x] 建立设计 token、响应式 app shell、加载/空状态和确认交互。

## 4. Feature implementation

- [x] 查询页接入 direct RAG 与 agent chat，展示真实回答、引用、request ID、失败状态和阶段流水线。
- [x] 文档页实现列表、单文件上传、详情/切片、索引/重索引和确认后删除；变更后精确失效缓存。
- [x] 调用记录页实现列表、详情、问题/回答/引用、模型、安全错误分类与真实阶段耗时。
- [x] 为窄屏实现堆叠面板，补齐键盘焦点、语义标签和 reduced-motion。

## 5. Integration and documentation

- [x] Vite 开发服务器仅监听回环地址并代理 `/api`；FastAPI 在生产构建存在时挂载静态资源与 SPA fallback。
- [x] 更新 README 和 `.trellis/spec/frontend/*` 为真实目录、状态、类型、组件和质量命令。
- [x] 更新相关 backend API/logging/ingestion specs，记录新增公开契约与本地敏感数据边界。

## 6. Validation gates

- [x] 后端：`uv run ruff check src tests`（全仓扫描另有 `.trellis/scripts` 既有问题）
- [x] 后端：`uv run mypy src`
- [x] 后端：`uv run pytest`
- [x] 前端：`pnpm install --frozen-lockfile`
- [x] 前端：`pnpm format:check && pnpm lint && pnpm typecheck && pnpm test --run && pnpm build`
- [x] 浏览器：Chrome DevTools 检查三页在 1440×1000、1024×768 和 390×844 的非空画面、导航、溢出与控制台；Lighthouse 可访问性和最佳实践均为 100。
- [x] 安全：确认无密钥、绝对路径、供应商原始错误和批量删除入口。

## 7. Rollback points

- 数据层变更后先运行 repository/workflow 测试，再接 API。
- API 合同通过后再接前端，前端失败不得改变旧查询接口可用性。
- 静态挂载最后接入；若构建集成失败，保留独立 API 与 Vite 开发模式。
