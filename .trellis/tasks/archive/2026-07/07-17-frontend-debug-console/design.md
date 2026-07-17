# 正式前端调试台技术设计

## 1. Architecture

正式客户端放在 `src/frontend`，作为独立 pnpm 包维护。开发时 Vite 仅监听回环地址并将 `/api` 代理到本机 FastAPI；生产构建输出由 FastAPI 同源挂载。`src/backend` 继续拥有文件、SQLite、Chroma、RAG 和日志读取能力，浏览器只访问公开 DTO。

```text
React pages
  -> typed API client + runtime decoder
  -> /api FastAPI routes
  -> application services/workflows
  -> fixed Markdown root | SQLite + Chroma | invocation JSON records
```

现有 `/rag/ask` 与 `/agent/chat` 保持兼容。调试台使用 `/api/rag/ask` 和 `/api/agent/chat`；兼容路径与新路径调用同一处理函数，不复制业务逻辑。

## 2. Backend Boundaries

### 2.1 Documents

- API 层只校验 multipart/路径参数并调用文档应用服务，不直接操作 Path、SQLAlchemy 或 Chroma。
- 新文档服务协调单文件安全写入、读取、切片、索引和删除。
- 上传先验证文件名、`.md` 后缀、大小上限和完整 UTF-8 内容，再以临时文件原子替换目标；客户端不能提交目录。
- 列表将固定根目录与 SQLite 状态合并为公开读模型。详情按现有 chunker 重新生成可检查切片，不从 Chroma 泄漏内部结构。
- 删除按 document_id 解析到已登记的相对文件名，并按单文档工作流清理 Chroma、SQLite 与一个明确源文件。任一步失败返回稳定错误并保留可诊断状态；不提供集合或目录删除。
- SQLite 通过 Alembic 迁移增加删除/查询所需能力，API DTO 不直接序列化 ORM 行。

建议接口：

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/api/documents` | 文档与索引状态列表 |
| POST | `/api/documents` | 上传一个 Markdown 文件 |
| GET | `/api/documents/{document_id}` | 文档元数据与切片详情 |
| POST | `/api/documents/{document_id}/index` | 索引或重新索引 |
| DELETE | `/api/documents/{document_id}` | 确认后删除一个文档 |

### 2.2 Queries and traces

- 查询工作流扩充项目自有的阶段计时器，明确记录 question processing、answer generation 和 citation mapping，不让 UI 由总耗时推算。
- 本地 invocation JSON 仍是敏感持久化源；新增 reader/projection 层读取未知 JSON、按 schema_version 验证、按 trace_id 聚合，并投影为安全的列表与详情 DTO。
- 公开详情包含问题、回答、引用摘录、模型、安全重命名错误分类和阶段耗时；过滤 API Key、供应商 payload、绝对路径、环境配置和内部日志位置。
- 日志文件缺失、部分写入、未知版本或坏 JSON 作为单条不可用记录隔离，不拖垮整个列表。

建议接口：

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/api/traces` | 按时间倒序分页的请求记录 |
| GET | `/api/traces/{trace_id}` | 安全聚合后的调用详情 |

## 3. Frontend Structure

采用最小但清晰的 feature-first 结构：

```text
src/frontend/
  src/app/          shell, router, providers
  src/api/          fetch client, schemas, shared errors
  src/features/query/
  src/features/documents/
  src/features/traces/
  src/components/   genuinely shared controls only
  src/styles/       Tailwind entry and design tokens
```

- React Router 管理三个页面的 URL 状态。
- TanStack Query 管理请求缓存、加载/错误状态和文档变更后的失效；表单选择等短生命周期状态留在组件内。
- Zod 仅在网络边界将 `unknown` 解码为共享 TypeScript DTO，组件不重复 cast 原始 payload。
- 不引入完整组件框架。使用 Tailwind v4 token、原生语义元素和 lucide-react；确认对话框、标签页、表格和状态反馈建立小型共享组件。

## 4. Visual Direction

主题是本地 RAG 检查仪器：冷白工作面、深石墨文字、蓝色交互、绿色成功、琥珀警告、红色失败。无渐变光斑；边框和留白承担分组。

- Palette: paper `#F7F8FA`, panel `#FFFFFF`, graphite `#20242B`, blue `#2563EB`, green `#15803D`, amber `#B45309`, red `#B42318`.
- Type: 系统 UI 字体用于正文，`ui-monospace` 用于 ID、耗时、分数和模型名；不依赖远程字体。
- Signature: 查询页的真实阶段流水线与下方对应检查面板联动，阶段选择直接切换当前证据，而不是装饰性进度条。
- Cards 只用于重复记录或真正框定的检查器；页面主体使用连续工作区和分隔线。

## 5. Versioning and Toolchain

- React 19.2.4、React DOM 19.2.4、Tailwind CSS 4.2.2、Vite 8.0.3、TypeScript 5.9.3。
- pnpm package manifest 使用兼容范围，`pnpm-lock.yaml` 固定完整解析；冻结安装用于 CI/验证。
- Vitest + React Testing Library + axe 覆盖组件和无障碍，ESLint 负责静态规则，oxfmt 负责格式化。
- 后端保持 `pyproject.toml` 最低版本约束与现有 `uv.lock`，使用 `uv sync --frozen`。

## 6. Compatibility and Rollback

- 不删除或重写用户的 `docs/frontend` 原型。
- 保留现有查询 API 路径和响应契约。
- 前端静态目录不存在时，FastAPI API 仍可独立启动，测试注入服务不依赖 Node 构建产物。
- 数据库变化只通过 Alembic 前进迁移；回滚前端可移除静态挂载而不影响旧 API。
- 文档删除属于显式单资源操作，前端要求确认，后端不接受列表、通配符或目录参数。

## 7. Main Trade-offs

- 选择 TanStack Query、React Router 和 Zod会增加三个依赖，但分别解决服务端状态、URL 导航和运行时契约，避免自制缓存、路由和重复 payload cast。
- 同源托管简化本地使用，但不是远程部署方案；若未来开放网络访问，必须另立任务设计认证和 CORS。
- 调用记录保留敏感调试内容符合单用户本机目标，但其 API 必须继续只给前端安全投影，不提供原始日志下载。
