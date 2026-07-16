# LangChain 调用日志

**状态：** MVP 实施规范
**组件：** `langchain`
**记录目录：** `data/logs/langchain/YYYY-MM-DD/`
**格式：** [调用记录 JSON 格式（v1）](./invocation-record-schema.md)

## 范围

当前 Agent 位于 `src/backend/agents/rag_agent.py`。它只注册 `answer_with_rag` 工具，外层入口为 `POST /agent/chat`。LangChain 负责 Agent 的模型调用与工具编排；它不拥有 LlamaIndex 查询、Chroma 或 API 响应。

因此，`langchain` 目录只记录 Agent 自己向聊天模型发出的调用。工具内部进入 RAG 工作流后产生的模型或 rerank 调用，由 `llamaindex`、`cohere` 等所属组件分别记录，不能把它们复制到 LangChain 记录中。

## 记录边界

每一次 LangChain 聊天模型运行创建一条记录：

| 字段 | 固定值或取值 |
| --- | --- |
| `component` | `langchain` |
| `operation` | `agent_model` |
| `route` | `/agent/chat` |
| `provider` | `openai_compatible`（由实际适配器决定） |
| `model` | 已配置的 `LLM_MODEL` 值 |
| `trace_id` | FastAPI 中间件生成或验证的 `X-Request-ID` |
| `parent_invocation_id` | 根 Agent 调用为 `null`；嵌套运行时使用直接父记录 ID |

LangChain 回调提供可用的 run ID 时，可写入 `message.id`；不得把未验证的 callback metadata 原样并入顶层追踪字段。token 用量只从模型响应的可靠 usage metadata 提取。回调或响应没有可靠 usage metadata 时，按格式规范记录 `availability: "unavailable"`。

完成记录必须保留 `AIMessage` 的 `content`、`id`、`type`、`name`、`example`、`additional_kwargs`、`response_metadata`、`tool_calls`、`invalid_tool_calls` 和 `usage_metadata`。工具参数同时保留 provider 原始字符串与 LangChain 解析后的结构化对象。

## 流式聚合

`model.stream()` 和 `model.astream()` 返回多个 `AIMessageChunk`。日志记录器不保存这些分片，也不生成逐块事件。它持续合并当前分片，结束后把聚合对象规范化为与 `model.invoke()` 相同的 `AIMessage` 字段：

```text
AIMessageChunk 1 ─┐
AIMessageChunk 2 ─┼─ 聚合 ─> 一个 message 对象 ─> 一个 JSON 文件
...               │
最终 metadata 块 ─┘
```

聚合时只保留当前结果和正在处理的 chunk。文本分片合并到一个完整 `content`；工具参数分片合并后分别写入 `additional_kwargs.tool_calls`、`tool_calls` 或 `invalid_tool_calls`；结束原因写入 `response_metadata.finish_reason`；末尾 usage 写入 `response_metadata.token_usage` 和 `usage_metadata`。

自定义 OpenAI 兼容端点可能不支持流式 token 用量。只有端点明确支持时才启用 `stream_usage`；未返回用量不影响 content 与工具调用聚合。

## 阶段与错误定位

| `stage` | 含义 | 失败时的默认 `error.code` | 操作员下一步 |
| --- | --- | --- | --- |
| `agent_model_request` | 已建立 Agent 模型请求，等待 provider 返回 | `model_provider_unavailable` | 查看同一 `trace_id` 是否已有下游记录；确认 provider 连通性与安全应用日志。 |
| `agent_model_response` | 模型正常返回，等待 Agent 处理结果 | `agent_response_invalid` | 检查 `message.tool_calls`、`invalid_tool_calls` 与同一 trace 的工具记录。 |
| `tool_invocation` | Agent 正在执行 `answer_with_rag` | `agent_tool_invocation_failed` | 转到同 trace 的 `llamaindex`、`cohere` 记录。 |
| `grounding_validation` | Agent 运行结束，检查是否恰好获得一个受约束的 RAG 结果 | `agent_grounding_failed` | 对照应用错误日志中的 `AgentGroundingError`；检查是否缺少或重复工具记录。 |

`agent_model_response` 不能证明整个 `/agent/chat` 请求已经成功：Agent 还可能未调用工具或违反单次受约束 RAG 结果规则。HTTP 的最终状态仍由 API 层决定。

## 成功与失败示例

Agent 在模型请求完成且工具调用可继续时，可将当前模型记录更新为 `succeeded`，即使整个 HTTP 请求随后在 RAG 层失败。这种分层结果是预期行为：排障时应以同一个 `trace_id` 串联各记录，而不是以任意单条记录替代整次请求的结论。

如果模型请求本身抛出异常，记录应为：

```json
{
  "outcome": "failed",
  "stage": "agent_model_request",
  "stream": {"enabled": true, "completed": false, "chunk_count": 6},
  "message": {
    "content": "已经收到的部分回答",
    "id": "run-example",
    "type": "ai",
    "name": null,
    "example": false,
    "additional_kwargs": {},
    "response_metadata": {},
    "tool_calls": [],
    "invalid_tool_calls": [],
    "usage_metadata": null
  },
  "tokens": {"availability": "unavailable", "input": null, "output": null, "total": null},
  "error": {
    "code": "model_provider_unavailable",
    "type": "RagSynthesisError",
    "retryable": true
  }
}
```

该片段只说明字段含义。失败记录可以保留已经生成的部分输出和工具参数，但不允许附加异常 message、输入消息或 provider 原始响应体。
