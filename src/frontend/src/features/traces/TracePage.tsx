import { useQuery } from "@tanstack/react-query"
import { Activity, Clock, LoaderCircle, Quote, RefreshCw } from "lucide-react"
import { useState } from "react"
import { api } from "../../api/client"

const stageNames: Record<string, string> = {
  question_processing: "问题处理",
  answer_generation: "回答生成",
  citation_mapping: "引用处理",
}

export function TracePage() {
  const [selected, setSelected] = useState<string | null>(null)
  const traces = useQuery({
    queryKey: ["traces"],
    queryFn: api.traces,
    refetchInterval: 5_000,
  })
  const detail = useQuery({
    queryKey: ["trace", selected],
    queryFn: () => api.trace(selected!),
    enabled: Boolean(selected),
  })

  return (
    <section
      aria-label="调用记录"
      className="admin-workspace-panel trace-workspace"
    >
      <header className="admin-panel-toolbar">
        <div>
          <Activity aria-hidden="true" />
          <h1>调用记录</h1>
          <span>安全投影后的问答、引用与阶段耗时</span>
        </div>
        <button
          aria-label="刷新调用记录"
          className="secondary compact-action"
          disabled={traces.isFetching}
          type="button"
          onClick={() => void traces.refetch()}
        >
          <RefreshCw
            aria-hidden="true"
            className={traces.isFetching ? "spin" : undefined}
          />
          刷新
        </button>
      </header>

      <div className="admin-panel-body traces-view">
        <div className="trace-list" aria-label="调用记录列表">
          {traces.error && traces.data ? (
            <div className="notice error" role="alert">
              {traces.error.message}
            </div>
          ) : null}
          {traces.isLoading ? (
            <div className="admin-state" role="status">
              <LoaderCircle aria-hidden="true" className="spin" />
              <strong>正在加载调用记录</strong>
            </div>
          ) : traces.error && !traces.data ? (
            <div className="admin-state" role="alert">
              <strong>{traces.error.message}</strong>
              <button
                className="secondary"
                type="button"
                onClick={() => void traces.refetch()}
              >
                重试
              </button>
            </div>
          ) : traces.data?.data.length ? (
            traces.data.data.map((trace) => (
              <button
                key={trace.trace_id}
                aria-pressed={selected === trace.trace_id}
                className={
                  selected === trace.trace_id
                    ? "trace-row selected"
                    : "trace-row"
                }
                type="button"
                onClick={() => setSelected(trace.trace_id)}
              >
                <span className={`outcome ${trace.outcome}`} />
                <span>
                  <strong>{trace.route ?? "local invocation"}</strong>
                  <code>{trace.trace_id.slice(0, 12)}</code>
                </span>
                <span>
                  <time>{new Date(trace.started_at).toLocaleString()}</time>
                  <code>{trace.duration_ms ?? "--"} ms</code>
                </span>
              </button>
            ))
          ) : (
            <div className="admin-state">
              <Activity aria-hidden="true" />
              <strong>还没有调用记录</strong>
              <span>运行查询后，记录会出现在这里。</span>
            </div>
          )}
        </div>

        <div className="trace-detail" aria-label="调用详情">
          {detail.isLoading ? (
            <div className="admin-state" role="status">
              <LoaderCircle aria-hidden="true" className="spin" />
              <strong>正在加载调用详情</strong>
            </div>
          ) : detail.error ? (
            <div className="admin-state" role="alert">
              <strong>{detail.error.message}</strong>
              <button
                className="secondary"
                type="button"
                onClick={() => void detail.refetch()}
              >
                重试
              </button>
            </div>
          ) : detail.data ? (
            <>
              <div className="trace-meta">
                <div>
                  <span>模型</span>
                  <code>{detail.data.data.model}</code>
                </div>
                <div>
                  <span>总耗时</span>
                  <strong>{detail.data.data.duration_ms ?? "--"} ms</strong>
                </div>
              </div>
              {detail.data.data.error_category ? (
                <div className="notice error" role="alert">
                  {detail.data.data.error_category}
                </div>
              ) : null}
              <section className="trace-section">
                <h2>
                  <Quote aria-hidden="true" />
                  用户问题
                </h2>
                <p>{detail.data.data.question ?? "未记录"}</p>
              </section>
              <section className="trace-section">
                <h2>
                  <Activity aria-hidden="true" />
                  模型回答
                </h2>
                <p>{detail.data.data.answer ?? "调用未产生回答"}</p>
              </section>
              <section className="trace-section">
                <h2>
                  <Clock aria-hidden="true" />
                  阶段耗时
                </h2>
                <div className="timing-list">
                  {detail.data.data.stages.map((stage) => (
                    <div key={stage.name}>
                      <span>{stageNames[stage.name] ?? stage.name}</span>
                      <strong>{stage.duration_ms} ms</strong>
                    </div>
                  ))}
                </div>
              </section>
              <section className="trace-section">
                <h2>引用内容</h2>
                {detail.data.data.sources.length ? (
                  detail.data.data.sources.map((source) => (
                    <blockquote key={source.chunk_id}>
                      <strong>{source.source_path}</strong>
                      <p>{source.excerpt ?? "此历史记录没有保存摘录。"}</p>
                    </blockquote>
                  ))
                ) : (
                  <p>没有保存引用内容。</p>
                )}
              </section>
            </>
          ) : (
            <div className="admin-state">
              <Activity aria-hidden="true" />
              <strong>选择一条调用</strong>
              <span>查看安全投影后的完整执行详情。</span>
            </div>
          )}
        </div>
      </div>
    </section>
  )
}
