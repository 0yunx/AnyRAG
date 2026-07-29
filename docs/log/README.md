# AnyRAG 调用日志规范

**状态：** MVP 实施规范
**适用范围：** 所有会发起模型或模型服务调用的 RAG 组件
**相关文档：** [记录格式](./invocation-record-schema.md)、[LangChain](./langchain.md)、[LlamaIndex](./llamaindex.md)

## 目标

调用日志用于排查一次 RAG 请求在哪个组件、哪个阶段停止。它不是业务审计日志，也不是 LangSmith 的替代品。日志保留 LangSmith 中排障所需的关联、运行时间、模型、用量和结果信息，但不上传到第三方服务。

一条外部模型或模型服务调用只对应一个 JSON 文件。文件先以 `started` 状态写入，调用结束后覆盖为 `succeeded` 或 `failed`。进程异常退出时，保留的 `started` 文件就是未完成调用的证据；不得在启动时自动删除它。

流式调用不保存逐个 chunk。记录器在内存中持续合并当前 `AIMessageChunk`，每个 chunk 合并后立即释放，最终写成与 `invoke()` 返回值一致的完整消息结构。模型中途报错时，可写入已经聚合出的部分消息，并用 `stream.completed: false` 标明它不是完整回答。

这里的“调用”指一次出站模型或模型服务请求，而不是 FastAPI 服务启动。服务启动本身没有模型调用时，不产生调用记录。

## 目录约定

规范文档与运行时数据必须分开：

```text
docs/log/                                  # 版本控制中的规范文档
├── README.md
├── invocation-record-schema.md
├── langchain.md
└── llamaindex.md

src/backend/loging/                        # 通用记录生命周期与 JSON 写入器
src/backend/agents/invocation_callback.py  # LangChain 回调适配

data/logs/                                 # 运行时生成；由 .gitignore 忽略
└── {component}/
    └── YYYY-MM-DD/
        └── {invocation_id}.json
```

`data/logs/` 是默认根目录；后续由单一应用配置项覆盖。不得把运行时 JSON 写进 `src/`，也不得忽略包含规范 Markdown 的 `docs/log/`。

文件名只使用 UUID 形式的 `invocation_id`，不包含问题、模型名、用户输入、路径或异常信息。

## 需要建立调用说明的组件

| 组件目录名 | 建立记录的时机 | 排障重点 |
| --- | --- | --- |
| `langchain` | Agent 对聊天模型的每次调用 | Agent 规划、工具调用前后、模型返回 |
| `llamaindex` | 查询引擎发起答案合成模型调用时 | 查询引擎构造、检索、答案合成、来源映射 |
| `cohere` | 后续需要独立的 provider 级记录时 | 请求发送、网络错误、服务端拒绝 |

FastAPI 中间件只负责提供 `X-Request-ID`，不会额外创建“模型调用”记录。它的请求 ID 会写入所有下游记录。`/agent/chat` 的一次 HTTP 请求通常会有 LangChain Agent 调用和经工具触发的 RAG 调用；两者共享 `trace_id`，但各自拥有不同的 `invocation_id`。

组件文档至少说明：何时创建记录、`operation` 和 `stage` 的可选值、可归因的错误码、可获得的 token 用量，以及操作员应查看的目录。新接入的模型服务必须在接入代码之前补充对应文档。

## 使用方法

1. 从 HTTP 响应或访问日志取得 `X-Request-ID`。
2. 在当天的 `data/logs/*/` 下查找 `trace_id` 相同的文件。
3. 按 `started_at` 排序，最后一个 `failed` 或仍为 `started` 的文件给出失败组件与 `stage`。
4. 根据组件文档中的错误码表定位处理边界；必要时再查看受访问控制的应用错误日志。

排障应使用 `trace_id`、`component`、`stage` 和时间字段。模型回答会保存在本地敏感记录中，但不应成为跨日志检索键；用户问题、API key 和异常原文不会写入调用 JSON。

## 写入与可用性规则

- 每次调用先原子写入一个 `started` 记录，结束后原子覆盖同一个文件；写临时同目录文件后再替换目标文件。
- 流式调用只保存聚合后的消息、是否完整和 chunk 数量，不保存 chunk 数组。最终 `content`、工具参数、结束原因和 token 用量与非流式消息使用同一字段。
- 写入失败不得改变 API 的成功/失败语义，也不得吞掉原本的业务异常。应用仅用现有标准日志记录一个安全的 `invocation_log_write_failed` 事件。
- JSON 的 UTF-8 编码、字段命名和错误码以[记录格式](./invocation-record-schema.md)为准。未知值使用规定的 `null` 或 `unavailable`，不猜测、不填零。
- 本规范不定义自动清理策略。日志保留与清理由部署运维策略负责，并且必须避免删除尚待排查的 `started` 记录。

## 禁止记录的内容

调用 JSON、文件名和目录均不得包含：

- 用户问题、系统提示词、检索片段或完整文档；
- API key、Authorization 头、cookie、`.env` 值、带凭据的 URL；
- 原始 provider 请求体、异常 message、堆栈或未序列化的 LangChain/LlamaIndex 内部对象；
- 客户端 IP、用户身份或未经脱敏的租户信息。

模型输出 `content`、工具参数、`additional_kwargs` 和 `response_metadata` 属于允许记录的本地敏感数据。它们只能写入被 Git 忽略的运行目录，不得提交、上传或复制到普通应用日志。
