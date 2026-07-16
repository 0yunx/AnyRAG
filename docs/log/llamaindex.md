# LlamaIndex 调用日志

**状态：** MVP 实施规范
**组件：** `llamaindex`
**记录目录：** `data/logs/llamaindex/YYYY-MM-DD/`
**格式：** [调用记录 JSON 格式（v1）](./invocation-record-schema.md)

## 记录范围

LlamaIndex 负责 AnyRAG 的检索、rerank、答案合成和来源映射。`POST /rag/ask` 会直接进入这条工作流；`POST /agent/chat` 则由 LangChain 工具进入同一条工作流。因此只记录 LangChain 会漏掉直接 RAG 请求，也无法区分 Agent 已成功调用模型但 RAG 内部失败的情况。

当前实现记录项目自有的 `LlamaIndexAnswerWorkflow.answer()`，每次工作流调用生成一个 JSON。它不启用 LlamaIndex 全局 callback，也不记录 SDK 内部每个事件，避免一次请求产生重复或无法解释的记录。

## 固定字段

| 字段 | 取值 |
| --- | --- |
| `event` | `rag_invocation` |
| `component` | `llamaindex` |
| `operation` | `rag_query` |
| `provider` | `openai_compatible` |
| `model` | 已配置的 `LLM_MODEL` |
| `trace_id` | FastAPI 的 `X-Request-ID` |
| `message` | `null` |
| `result` | 项目级 RAG 结果；失败时为 `null` |

Agent 工具和直接 RAG 路由都显式传入同一个 `InvocationContext`。同一 `/agent/chat` 请求下的 LangChain 与 LlamaIndex 文件共享 `trace_id`，但拥有不同的 `invocation_id`。

## 阶段与错误码

| `stage` | 含义 | 失败错误码 |
| --- | --- | --- |
| `validation` | 检查问题和检索数量 | `rag_retrieval_invalid` |
| `query_engine_creation` | 建立查询引擎和 reranker | `rag_retrieval_failed` 或 `rag_synthesis_failed` |
| `query_execution` | 执行检索、rerank 和答案合成 | `rag_retrieval_failed` 或 `rag_synthesis_failed` |
| `rerank` | 已识别为 Cohere 网络或服务失败 | `reranker_network_unavailable` 或 `reranker_service_unavailable` |
| `source_mapping` | 将来源节点转换为项目 DTO | `rag_source_mapping_failed` |
| `answer_mapping` | 检查合成回答的类型和内容 | `rag_response_invalid` 或 `rag_response_empty` |
| `completed` | 已得到 `answered` 或 `no_match` | 无 |

当前查询引擎没有向项目边界暴露可靠的单次 token 用量，因此 LlamaIndex 记录使用 `tokens.availability: "unavailable"`。不得用回答长度估算 token，也不得借用同一 trace 下的 LangChain token。

## Result 结构

```json
{
  "status": "answered",
  "content": "完整的 RAG 回答",
  "sources": [
    {
      "document_id": "doc-1",
      "chunk_id": "chunk-1",
      "source_path": "guide.md",
      "score": 0.82
    }
  ],
  "source_count": 1
}
```

`content` 是最终返回给 API 的完整回答，属于本地敏感日志。`sources` 不含 excerpt 或节点正文。用户问题、检索片段、prompt、provider 原始响应和异常 message 均不得写入文件。
