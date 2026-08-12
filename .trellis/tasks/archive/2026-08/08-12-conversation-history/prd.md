# 对话历史持久化：会话与轮次存储

## Goal

让用户切换页面后再回来，能恢复之前的问答对话历史。当前对话轮次只存在
前端 `useState` 内存里，组件卸载即销毁。需要后端持久化会话和轮次，前端
从 API 加载历史，"历史"按钮从 disabled 变为可用。

## Background / Confirmed Facts

- 前端 `RetrievalPage.tsx:232`：`const [turns, setTurns] = useState<ConversationTurn[]>([])`
  ——纯内存，无持久化。
- 前端"历史"按钮是 `disabled`，标注 `sr-only` 文案 `"后端 SQL 对话记录尚未接入"`。
- 前端设置面板底部注明 `"当前后端尚未接入多轮上下文和 SQL 对话历史，每次发送都是独立请求"`。
- 后端问答入口：`POST /api/rag/ask`（`AnswerRagWorkflow`）和 `POST /api/agent/chat`
  （`AgentChatWorkflow`），返回 `RagResponse`（含 answer、sources、retrieval、reranker）。
- 后端 persistence 层已有 `DocumentState`、`SourceState`、`IngestionJob` 等 SQLAlchemy
  模型，使用 `DeclarativeBase`，alembic 管理迁移。
- 后端 `InvocationLogger` 写的是 trace 级别的模型调用日志（data/logs/），
  不是面向用户的对话历史。
- 当前无 `conversation_sessions` / `conversation_turns` 表。

## Decisions

- **D1 用 SQLite 表持久化**，与现有 graph 元数据同库（`data/anyrag.sqlite3`），
  通过 alembic 迁移建表。不引入额外数据库。
- **D2 一次问答 = 一个 session + 一个 turn**。用户不显式创建会话：
  首次发送时后端自动创建 session，返回 `session_id`；后续发送带 `session_id`
  续轮。前端无 session 时用 `POST /api/conversations` 隐式创建。
- **D3 turn 存完整请求与响应快照**：question、retrieval_mode、top_k、answer、
  sources（JSON）、status、error。支持离线回看，不依赖 trace 日志。
- **D4 会话列表 API 返回摘要**（最近一条 question、轮次数、最后更新时间），
  分页倒序，供前端历史面板展示。
- **D5 不做多轮上下文注入**（不改 RAG workflow 的 context 传递）。本任务只
  做历史持久化与恢复 UI。多轮上下文是 context-compression follow-up 的范围。
- **D6 前端"历史"按钮启用**，点击打开会话列表；点击会话恢复该会话全部
  turns 到 RetrievalPage。切换页面后若有 active session_id，自动恢复。

## Requirements

### R1 数据模型
- `conversation_sessions` 表：`session_id`（PK）、`workspace_id`、`title`（默认
  首条 question 前 40 字）、`created_at`、`updated_at`。
- `conversation_turns` 表：`turn_id`（PK）、`session_id`（FK）、`turn_no`（序号）、
  `question`、`mode`（rag/agent）、`retrieval_mode`、`top_k`、`status`
  （answered/no_match/error）、`answer`（Text）、`sources_json`（Text，JSON）、
  `error`（Text nullable）、`request_id`（nullable，关联 trace）、`created_at`。
- 级联删除：删 session 则删其 turns。

### R2 后端 API
- `POST /api/conversations`：创建空会话，返回 `{ session_id, title, created_at }`。
- `GET /api/conversations?limit=20`：返回会话摘要列表（倒序），含 `turn_count`
  和 `last_question`。
- `GET /api/conversations/{session_id}`：返回会话详情含全部 turns（正序）。
- `POST /api/rag/ask` 和 `POST /api/agent/chat` 增加 `session_id` 可选参数：
  传入则记录 turn；不传则不记录（向后兼容）。返回体增加 `session_id` 和
  `turn_id` 字段。

### R3 前端适配
- `RetrievalPage`：`turns` 改为从 API 加载（`GET /api/conversations/{id}`），
  不再纯靠 `useState`。内存 state 仍用于即时渲染，但初始化时从 API hydrate。
- "历史"按钮 `disabled` 移除，点击打开会话列表弹层（或路由到历史页面）。
- 页面挂载时若有 `activeSessionId`（localStorage 持久化），自动 fetch 恢复。
- 发送问答时带上 `session_id`；若没有则先 `POST /api/conversations` 创建再发。

### R4 迁移
- `20260812_conversation_history.py`：建两张表 + downgrade（drop tables）。
- 遵循现有迁移文件风格（如 `20260802_ingestion_jobs.py`）。

## Out of Scope

- 多轮上下文注入（把历史 turns 拼入 prompt context）——context-compression
  follow-up 的范围。
- 会话标题编辑、收藏、删除 UI（API 可预留 DELETE，但 UI 不做）。
- 跨工作空间共享会话。
- 流式回答的增量持久化（回答完成后整体存）。

## Acceptance Criteria

- [ ] AC1：发送一个问题后，`conversation_turns` 表有一条记录，含完整 answer
  和 sources_json。
- [ ] AC2：切换页面再回来，RetrievalPage 能恢复之前的对话轮次。
- [ ] AC3："历史"按钮可点击，展示会话列表；点击会话可恢复其全部轮次。
- [ ] AC4：`GET /api/conversations` 返回倒序摘要列表，含 turn_count 和
  last_question。
- [ ] AC5：不传 session_id 时问答行为与现在完全一致（向后兼容，不报错）。
- [ ] AC6：`pytest`（新测试 + 全量）、`ruff`、`mypy`、前端 `vitest`/`tsc` 全绿。
- [ ] AC7：alembic upgrade/downgrade 可正常执行。
