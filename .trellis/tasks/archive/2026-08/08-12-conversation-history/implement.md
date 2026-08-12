# 执行计划：对话历史持久化

## 前置阅读（trellis-before-dev 必读）

- .trellis/spec/backend/directory-structure.md
- .trellis/spec/backend/database-guidelines.md（迁移纪律）
- .trellis/spec/backend/api-guidelines.md（路由/DTO/错误映射）
- .trellis/spec/backend/quality-guidelines.md（测试门槛）
- .trellis/tasks/08-12-conversation-history/design.md

## 里程碑与顺序

### M1 数据模型 + 迁移（rollback 点：两个新文件 + 迁移）

- [ ] src/backend/persistence/conversation_models.py: ConversationSession + ConversationTurn
- [ ] migrations/versions/20260812_conversation_history.py（含 downgrade）
- [ ] migrations/env.py 确保 import 新模型
- [ ] 单元测试: 表创建、字段约束
- 验证: uv run alembic upgrade head && uv run alembic downgrade -1 && uv run alembic upgrade head

### M2 Repository 层（rollback 点：新文件）

- [ ] src/backend/persistence/conversation_repository.py: ConversationRepository
- [ ] 测试 tests/backend/persistence/test_conversation_repository.py:
  session CRUD、turn 追加、级联删除、turn_no 自增、list 倒序
- 验证: pytest tests/backend/persistence/test_conversation_repository.py -q && ruff check && mypy

### M3 API 路由（rollback 点：app.py 新增路由 + 修改 ask/chat）

- [ ] api/app.py: POST/GET/GET/DELETE /api/conversations 路由
- [ ] AskRagRequest / AgentChatRequest 增加 session_id 可选字段
- [ ] RagResponse 增加 session_id / turn_id 可选字段
- [ ] ask_rag / agent_chat: answer 成功后若有 session_id 则写 turn
- [ ] 测试 tests/backend/api/test_conversations.py:
  CRUD 路由、不传 session_id 向后兼容、传 session_id 写 turn
- 验证: pytest tests/backend/api/test_conversations.py -q && ruff check && mypy

### M4 前端适配（rollback 点：client + schemas + RetrievalPage）

- [ ] api/client.ts: 新增 conversation API 方法、ask 加 sessionId 参数
- [ ] api/schemas.ts: 新增 conversation schemas、ragResponse 加 session_id/turn_id
- [ ] RetrievalPage.tsx: hydrate 逻辑、历史按钮启用、发送带 session_id
- [ ] 测试: RetrievalPage.test.tsx 更新
- 验证: cd src/frontend; pnpm vitest run; pnpm tsc --noEmit

### M5 收敛

- [ ] 全量: pytest、ruff check、mypy、前端测试
- [ ] 人工验收 AC1-AC7
- [ ] trellis-check 质量门 -> spec 更新 -> commit

## 验证命令汇总

    uv run alembic upgrade head
    uv run pytest -q
    uv run ruff check src tests
    uv run mypy
    cd src/frontend; pnpm vitest run; pnpm tsc --noEmit

## 注意事项

- session_id 可选，不传时行为完全不变（向后兼容）。
- 不批量删除文件；迁移 downgrade 用 alembic 标准流程。
- 默认测试全离线: mock answer_rag，不依赖真实 LLM/Qdrant。
