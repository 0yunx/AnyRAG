import { useMutation, useQuery } from "@tanstack/react-query"
import {
  Bot,
  Boxes,
  GitFork,
  Layers3,
  Play,
  Search,
  Sparkles,
} from "lucide-react"
import { FormEvent, useState } from "react"
import { api } from "../../api/client"
import type { RetrievalMode } from "../../api/schemas"

const stageNames: Record<string, string> = {
  question_processing: "问题处理",
  answer_generation: "回答生成",
  citation_mapping: "引用处理",
}

export function QueryPage() {
  const [question, setQuestion] = useState("")
  const [mode, setMode] = useState<"rag" | "agent">("rag")
  const [retrievalMode, setRetrievalMode] = useState<RetrievalMode>("mix")
  const [topK, setTopK] = useState(5)
  const query = useMutation({
    mutationFn: () => api.ask(mode, question.trim(), topK, retrievalMode),
  })
  const trace = useQuery({
    queryKey: ["trace", query.data?.requestId],
    queryFn: () => api.trace(query.data!.requestId!),
    enabled: Boolean(query.data?.requestId),
    retry: 2,
    refetchInterval: (state) => (state.state.data ? false : 500),
  })

  function submit(event: FormEvent) {
    event.preventDefault()
    if (question.trim()) query.mutate()
  }

  return (
    <section className="page">
      <header className="page-header">
        <div>
          <p className="eyebrow">RAG workspace</p>
          <h1>查询调试</h1>
          <p>运行真实检索，并沿执行阶段检查回答依据。</p>
        </div>
      </header>
      <form className="query-composer" onSubmit={submit}>
        <div className="mode-toolbar">
          <div className="segmented" aria-label="回答模式">
            <button
              type="button"
              className={mode === "rag" ? "selected" : ""}
              onClick={() => setMode("rag")}
            >
              <Search />
              RAG
            </button>
            <button
              type="button"
              className={mode === "agent" ? "selected" : ""}
              onClick={() => setMode("agent")}
            >
              <Bot />
              Agent
            </button>
          </div>
          <div className="segmented retrieval-modes" aria-label="检索模式">
            {([
              ["direct", "直接", Search],
              ["entity", "实体", Boxes],
              ["relation", "关系", GitFork],
              ["mix", "混合", Layers3],
            ] as const).map(([value, label, Icon]) => (
              <button
                type="button"
                className={retrievalMode === value ? "selected" : ""}
                onClick={() => setRetrievalMode(value)}
                key={value}
              >
                <Icon aria-hidden="true" />
                {label}
              </button>
            ))}
          </div>
        </div>
        <label htmlFor="question">问题</label>
        <textarea
          id="question"
          name="question"
          value={question}
          onChange={(event) => setQuestion(event.target.value)}
          placeholder="输入一个关于已索引文档的问题"
          maxLength={4000}
        />
        <div className="form-actions">
          <label className="number-field">
            返回来源{" "}
            <input
              id="similarity-top-k"
              name="similarity_top_k"
              type="number"
              min="1"
              max="50"
              value={topK}
              onChange={(event) => setTopK(Number(event.target.value))}
            />
          </label>
          <button
            className="primary"
            disabled={!question.trim() || query.isPending}
          >
            <Play />
            {query.isPending ? "运行中" : "运行查询"}
          </button>
        </div>
      </form>

      {query.error ? (
        <div className="notice error" role="alert">
          {query.error.message}
        </div>
      ) : null}
      {query.data ? (
        <div className="query-result">
          {query.data.data.degraded ? (
            <div className="notice warning" role="status">
              当前结果使用降级路径
              {query.data.data.retrieval?.reasons.length
                ? `：${query.data.data.retrieval.reasons.join("；")}`
                : null}
            </div>
          ) : null}
          {query.data.data.retrieval || query.data.data.reranker ? (
            <div className="route-ledger" aria-label="检索路径状态">
              <div>
                <span>检索路径</span>
                <strong>
                  {query.data.data.retrieval?.effective_routes.join(" / ") ??
                    "direct"}
                </strong>
              </div>
              <div>
                <span>重排</span>
                <strong>{query.data.data.reranker?.status ?? "未报告"}</strong>
              </div>
              <div>
                <span>请求模式</span>
                <strong>
                  {query.data.data.retrieval?.requested_mode ?? retrievalMode}
                </strong>
              </div>
            </div>
          ) : null}
          <div className="pipeline" aria-label="执行阶段">
            {(trace.data?.data.stages ?? []).map((stage) => (
              <div className="stage" key={stage.name}>
                <span>{stageNames[stage.name] ?? stage.name}</span>
                <strong>{stage.duration_ms} ms</strong>
              </div>
            ))}
            {!trace.data ? (
              <div className="stage pending">正在读取阶段记录</div>
            ) : null}
          </div>
          <div className="result-grid">
            <article className="inspector answer">
              <div className="inspector-title">
                <Sparkles />
                最终回答 <code>{query.data.requestId?.slice(0, 8)}</code>
              </div>
              <p>{query.data.data.answer}</p>
            </article>
            <aside className="inspector sources">
              <div className="inspector-title">
                引用来源 <span>{query.data.data.sources.length}</span>
              </div>
              {query.data.data.sources.length ? (
                query.data.data.sources.map((source, index) => (
                  <article key={source.chunk_id} className="source">
                    <div>
                      <strong>
                        {index + 1}. {source.source_path}
                      </strong>
                      <code>{source.score?.toFixed(3) ?? "--"}</code>
                    </div>
                    <p>{source.excerpt}</p>
                    {source.retrieval_paths.length ? (
                      <div className="source-routes" aria-label="来源检索路径">
                        {source.retrieval_paths.map((route) => (
                          <span className="route-chip" key={route}>
                            {route}
                            {source.route_scores[route] !== undefined
                              ? ` ${source.route_scores[route].toFixed(3)}`
                              : ""}
                          </span>
                        ))}
                      </div>
                    ) : null}
                  </article>
                ))
              ) : (
                <p className="empty">没有找到匹配来源。</p>
              )}
            </aside>
          </div>
        </div>
      ) : (
        <div className="empty-state">
          <Search />
          <strong>等待一次真实查询</strong>
          <span>结果、引用和阶段耗时会显示在这里。</span>
        </div>
      )}
    </section>
  )
}
