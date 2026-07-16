# 调用记录 JSON 格式（v1）

**状态：** MVP 实施规范
**上位文档：** [调用日志规范](./README.md)

## 一条记录的生命周期

调用开始时写入 `outcome: "started"`。完成时以同一个文件覆盖为 `"succeeded"` 或 `"failed"`。除了这两次对同一文件的更新，不得为同一次调用创建第二个 JSON 文件。

`started` 记录没有 `finished_at` 和 `duration_ms`，`message`、`result` 均为 `null`，token 全部为 `null`。若进程退出或最终写入失败，它可以长期保持 `started`，表示结果未知，不可被解释成失败或成功。

## 顶层字段

| 字段 | 类型 | 规则 |
| --- | --- | --- |
| `schema_version` | string | 固定为 `"1"`。破坏兼容性时升主版本。 |
| `event` | string | LangChain 模型调用为 `"model_invocation"`；LlamaIndex RAG 工作流为 `"rag_invocation"`。 |
| `invocation_id` | UUID string | 单次出站调用的唯一 ID，同时是文件名。 |
| `trace_id` | string | HTTP `X-Request-ID`；若无 HTTP 请求，由调用边界生成 UUID。 |
| `parent_invocation_id` | UUID string or null | 直接父调用；HTTP 根调用为 `null`。 |
| `component` | string | `langchain`、`llamaindex` 或 `cohere`。 |
| `operation` | string | 组件定义的稳定操作名，例如 `agent_model` 或 `answer_synthesis`。 |
| `stage` | string | 最后成功到达或失败发生的受控阶段名。 |
| `provider` | string | 已配置的服务类别或供应商名称；不含 URL。 |
| `model` | string | 已配置的模型标识；不写入模型返回内容。 |
| `route` | string or null | 固定 API 路由，如 `/agent/chat`；非 HTTP 调用为 `null`。 |
| `started_at` | RFC 3339 UTC string | 调用前生成。 |
| `finished_at` | RFC 3339 UTC string or null | `started` 时为 `null`。 |
| `duration_ms` | non-negative integer or null | 以单调时钟计算；`started` 时为 `null`。 |
| `outcome` | string | `started`、`succeeded`、`failed`。 |
| `stream` | object | 是否流式、是否完整、收到的 chunk 数量；见下文。 |
| `message` | object or null | LangChain 记录规范化为 `model.invoke()` 返回的完整 `AIMessage` 字段；其他组件为 `null`。 |
| `result` | object or null | 非 LangChain 组件的项目级结果；LangChain 模型记录为 `null`。 |
| `tokens` | object | 见下表。 |
| `error` | object or null | 成功和开始状态为 `null`；失败时必须存在。 |

## Message 对象

`message` 保留 LangChain `AIMessage` 的完整可序列化结果：

| 字段 | 类型 | 规则 |
| --- | --- | --- |
| `content` | string or content-block array | 保存完整模型输出。流式调用先聚合所有文本分片，再写入一个完整值。 |
| `id` | string or null | LangChain/provider 返回的消息或 run ID。 |
| `type` | string | 统一为 `"ai"`，流式聚合结果不保留 `"AIMessageChunk"` 类型。 |
| `name` | string or null | 原样保留。 |
| `example` | boolean | 原样保留。 |
| `additional_kwargs` | object | 保留拒绝信息、provider 工具调用等附加字段。 |
| `response_metadata` | object | 保留 token usage、模型名、指纹、结束原因、logprobs 等返回元数据。 |
| `tool_calls` | array | 保留 LangChain 解析后的工具名、结构化参数、调用 ID 和类型。 |
| `invalid_tool_calls` | array | 保留无法解析的工具调用，便于定位流式参数拼接错误。 |
| `usage_metadata` | object or null | LangChain 归一化后的输入、输出和总 token；provider 未返回时为 `null`。 |

`additional_kwargs.tool_calls[].function.arguments` 中的原始 JSON 字符串和 `tool_calls[].args` 中的结构化参数都要保留。两者虽然包含重复信息，但分别用于检查 provider 原始结果和 LangChain 解析结果。

消息字段属于本地敏感数据。写入前仍须移除凭据、认证头和带凭据的 URL；不得截断 `content` 或工具参数，否则一次记录无法还原完整返回结果。

## Result 对象

`result` 只保存组件经过项目边界转换后的结果，不序列化 SDK 内部对象。当前 LlamaIndex 结果包含 `status`、完整回答 `content`、`sources` 和 `source_count`。每个 source 只保留 `document_id`、`chunk_id`、相对 `source_path` 和 `score`，不保存检索片段。

LangChain 模型记录以 `message` 为准，`result` 必须为 `null`；LlamaIndex 工作流记录以 `result` 为准，`message` 必须为 `null`。

## Stream 对象

```json
{
  "enabled": true,
  "completed": true,
  "chunk_count": 18
}
```

非流式调用使用 `enabled: false`、`completed: true`、`chunk_count: null`。流式调用逐块合并 `AIMessageChunk`，内存中只保留当前聚合结果和正在处理的 chunk，不保留 chunk 列表。正常读到流结束后设为 `completed: true`；中途异常时设为 `false`，`message` 可保存已经聚合的部分结果。

文本、工具调用参数、`finish_reason` 和 `usage_metadata` 可能来自不同 chunk。它们全部合并进最终 `message`，记录格式不暴露分片差异。若 provider 不支持流式用量，`message.usage_metadata` 为 `null`，顶层 `tokens.availability` 为 `unavailable`。

## Token 对象

```json
{
  "availability": "reported",
  "input": 124,
  "output": 38,
  "total": 162
}
```

| 字段 | 规则 |
| --- | --- |
| `availability` | `reported` 表示 provider 明确返回用量；`unavailable` 表示没有可靠数据。 |
| `input`、`output`、`total` | `reported` 时为非负整数；`unavailable` 时全部为 `null`。只有 provider 明确报告 0 时才可记录 0。 |

允许 provider 只报告部分用量：仍使用 `reported`，未报告的字段设为 `null`。`total` 不得由输入与输出相加推测；只有 provider 返回总数时才填写。LangChain 记录中的顶层 `tokens` 是 `message.usage_metadata` 的跨组件索引，不得从 `response_metadata.token_usage` 再次累加。

## 错误对象

```json
{
  "code": "model_provider_unavailable",
  "type": "RagSynthesisError",
  "retryable": true
}
```

| 字段 | 类型 | 规则 |
| --- | --- | --- |
| `code` | string | 稳定、安全的项目错误码。 |
| `type` | string | 项目定义异常的类名；未知内部异常使用 `unexpected_error`。 |
| `retryable` | boolean | 只表达是否可能通过重试恢复，不泄漏 provider 原始错误。 |

`error` 中不得有 `message`、`stacktrace`、`request`、`response` 或 provider 原始错误码字段。

## 完成记录示例

```json
{
  "schema_version": "1",
  "event": "model_invocation",
  "invocation_id": "d6ae7d8c-dbd7-4cf9-b4da-8d0cc5b7ffdb",
  "trace_id": "4e7b7e8458a047bc8bde7dd64dc5c33f",
  "parent_invocation_id": null,
  "component": "langchain",
  "operation": "agent_model",
  "stage": "agent_model_response",
  "provider": "openai_compatible",
  "model": "configured-model-name",
  "route": "/agent/chat",
  "started_at": "2026-07-16T12:30:00.123Z",
  "finished_at": "2026-07-16T12:30:01.247Z",
  "duration_ms": 1124,
  "outcome": "succeeded",
  "stream": {
    "enabled": true,
    "completed": true,
    "chunk_count": 18
  },
  "message": {
    "content": "这是模型生成的完整回答文本。",
    "id": "run-b02f8319-cfb2-48a5-bc65-5c0dbfaecba8-0",
    "type": "ai",
    "name": null,
    "example": false,
    "additional_kwargs": {
      "tool_calls": [
        {
          "id": "call_abc123xyz",
          "type": "function",
          "function": {
            "name": "get_weather",
            "arguments": "{\"location\": \"Beijing\"}"
          }
        }
      ],
      "refusal": null
    },
    "response_metadata": {
      "token_usage": {
        "completion_tokens": 15,
        "prompt_tokens": 12,
        "total_tokens": 27
      },
      "model_name": "configured-model-name",
      "system_fingerprint": "fp_example",
      "finish_reason": "stop",
      "logprobs": null
    },
    "tool_calls": [
      {
        "name": "get_weather",
        "args": {"location": "Beijing"},
        "id": "call_abc123xyz",
        "type": "tool_call"
      }
    ],
    "invalid_tool_calls": [],
    "usage_metadata": {
      "input_tokens": 12,
      "output_tokens": 15,
      "total_tokens": 27
    }
  },
  "tokens": {
    "availability": "reported",
    "input": 12,
    "output": 15,
    "total": 27
  },
  "error": null
}
```

示例中的 ID、时间和模型名仅展示格式，不代表真实调用数据。
