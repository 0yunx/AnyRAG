# Design: 对话历史持久化

## 1. 数据模型

两张新表，与现有 graph 元数据同库（data/anyrag.sqlite3）。

### conversation_sessions

| 列 | 类型 | 约束 | 说明 |
| --- | --- | --- | --- |
| session_id | String(255) | PK | UUID hex |
| workspace_id | String(128) | NOT NULL | 默认 "default" |
| title | String(128) | NOT NULL | 首条 question 前 40 字 |
| created_at | DateTime(tz) | NOT NULL | |
| updated_at | DateTime(tz) | NOT NULL | |

Index: (workspace_id, updated_at DESC) - 会话列表查询。

### conversation_turns

| 列 | 类型 | 约束 | 说明 |
| --- | --- | --- | --- |
| turn_id | String(255) | PK | UUID hex |
| session_id | String(255) | FK sessions CASCADE | |
| turn_no | Integer | NOT NULL | session 内自增序号 |
| question | Text | NOT NULL | |
| mode | String(16) | NOT NULL | "rag" / "agent" |
| retrieval_mode | String(16) | NOT NULL | direct/entity/relation/mix |
| top_k | Integer | NOT NULL | |
| status | String(16) | NOT NULL | answered/no_match/error |
| answer | Text | NOT NULL | |
| sources_json | Text | NOT NULL | JSON 序列化的 sources 数组 |
| error | Text | nullable | |
| request_id | String(255) | nullable | 关联 trace |
| created_at | DateTime(tz) | NOT NULL | |

Index: (session_id, turn_no) - 按会话正序加载轮次。
UniqueConstraint: (session_id, turn_no) - 防止重复序号。

## 2. SQLAlchemy 模型

新文件 src/backend/persistence/conversation_models.py:
- ConversationSession(Base) 和 ConversationTurn(Base) 类。
- 不污染现有 models.py（已 728 行），新建独立文件降低耦合。
- migrations/env.py 需 import 新模型以纳入 autogenerate 范围。

## 3. Repository 层

新文件 src/backend/persistence/conversation_repository.py:
- ConversationRepository（async，复用 AsyncGraphRepository 的 engine 模式）。
- 方法:
  - create_session(workspace_id) -> ConversationSession
  - list_sessions(workspace_id, limit=20) -> list[SessionSummary]（倒序）
  - get_session(session_id) -> SessionDetail | None（含 turns 正序）
  - add_turn(session_id, ...) -> ConversationTurn
  - delete_session(session_id) -> None

## 4. API 路由

在 api/app.py 新增路由（紧跟 traces 路由后）:

    POST   /api/conversations              -> 创建空会话
    GET    /api/conversations?limit=20     -> 会话摘要列表
    GET    /api/conversations/{session_id}  -> 会话详情含 turns
    DELETE /api/conversations/{session_id}  -> 删除会话（级联 turns）

修改现有路由:
- POST /api/rag/ask 和 POST /api/agent/chat 的 request body 增加可选
  session_id: str | None。answer 成功后若有 session_id 则写 turn。
- 响应体 RagResponse 增加可选 session_id 和 turn_id 字段。

## 5. 前端改动

### API client (client.ts)
- 新增 api.conversations()、api.conversation(id)、api.createConversation()。
- api.ask() 签名增加可选 sessionId 参数，传入 body。

### RetrievalPage
- useState 仍保留，但挂载时若有 activeSessionId（localStorage）则
  GET /api/conversations/{id} hydrate turns。
- 发送时: 无 activeSessionId -> 先 POST /api/conversations -> 拿到 id
  存 localStorage -> 带上 session_id 发问答。
- "历史"按钮移除 disabled，点击打开会话列表弹层。
- 会话列表项点击 -> GET /api/conversations/{id} -> setTurns 恢复。

### schemas.ts
- 新增 conversationSummarySchema、conversationTurnSchema、
  conversationDetailSchema。
- ragResponseSchema 增加 session_id 和 turn_id 可选字段。

## 6. 迁移

migrations/versions/20260812_conversation_history.py:
- upgrade(): CREATE TABLE conversation_sessions + conversation_turns + indexes。
- downgrade(): DROP TABLE conversation_turns + conversation_sessions。
- 风格对齐 20260802_ingestion_jobs.py。

## 7. 测试

### 后端
- tests/backend/persistence/test_conversation_repository.py:
  session CRUD、turn 追加、级联删除、turn_no 自增。
- tests/backend/api/test_conversations.py:
  POST/GET/DELETE 路由、不传 session_id 向后兼容、传 session_id 写 turn。
- 默认离线，不依赖真实 LLM/Qdrant（mock answer_rag）。

### 前端
- RetrievalPage.test.tsx: 更新模拟 activeSessionId 的 hydrate、
  历史按钮可点击、发送时带 session_id。

## 8. 风险文件

| 文件 | 风险 | 缓解 |
| --- | --- | --- |
| api/app.py | 改 ask_rag / agent_chat 签名 | session_id 可选，不传行为不变 |
| frontend RetrievalPage.tsx | 大文件改动 | 保持现有结构，加 hydrate 逻辑 |
| persistence/models.py | 避免膨胀 | 新表放独立文件 |
