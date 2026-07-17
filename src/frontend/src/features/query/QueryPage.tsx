import { useMutation, useQuery } from "@tanstack/react-query"
import { Bot, Play, Search, Sparkles } from "lucide-react"
import { FormEvent, useState } from "react"
import { api } from "../../api/client"

const stageNames: Record<string, string> = {
  question_processing: "问题处理",
  answer_generation: "回答生成",
  citation_mapping: "引用处理",
}

export function QueryPage() {
  const [question, setQuestion] = useState("")
  const [mode, setMode] = useState<"rag" | "agent">("rag")
  const [topK, setTopK] = useState(5)
  const query = useMutation({
    mutationFn: () => api.ask(mode, question.trim(), topK),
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
        <div className="segmented" aria-label="查询模式">
          <button
            type="button"
            className={mode === "rag" ? "selected" : ""}
            onClick={() => setMode("rag")}
          >
            <Search />
            直接 RAG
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
