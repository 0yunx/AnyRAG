import { useMutation, useQuery } from "@tanstack/react-query"
import {
  Bot,
  Boxes,
  ChevronDown,
  Clock3,
  Eraser,
  GitFork,
  History,
  Layers3,
  LoaderCircle,
  RotateCcw,
  Search,
  Send,
  Settings2,
  Sparkles,
  TriangleAlert,
} from "lucide-react"
import { FormEvent, useEffect, useRef, useState } from "react"
import { api } from "../../api/client"
import type {
  ConversationSummary,
  ConversationTurn as ConversationTurnRecord,
  RagResponse,
  RetrievalMode,
} from "../../api/schemas"

type QueryMode = "rag" | "agent"

type TurnRequest = {
  mode: QueryMode
  retrievalMode: RetrievalMode
  topK: number
}

type AskResult = {
  data: RagResponse
  requestId: string | null
}

type ConversationTurn = {
  id: string
  question: string
  request: TurnRequest
  state: "pending" | "success" | "error"
  response?: AskResult
  error?: string
}

const retrievalModes: Array<[RetrievalMode, string, typeof Search]> = [
  ["direct", "直接", Search],
  ["entity", "实体", Boxes],
  ["relation", "关系", GitFork],
  ["mix", "混合", Layers3],
]

type DiagnosticProps = {
  requestId: string | null
  response: RagResponse
  fallbackMode: RetrievalMode
}

function TurnDiagnostics({
  requestId,
  response,
  fallbackMode,
}: DiagnosticProps) {
  const [expanded, setExpanded] = useState(false)
  const trace = useQuery({
    queryKey: ["trace", requestId],
    queryFn: () => api.trace(requestId!),
    enabled: expanded && Boolean(requestId),
    retry: false,
  })
  const retrieval = response.retrieval
  const reranker = response.reranker

  return (
    <details className="turn-diagnostics">
      <summary onClick={() => setExpanded((current) => !current)}>
        <span>查看诊断</span>
        <ChevronDown aria-hidden="true" />
      </summary>
      {expanded ? (
        <div className="turn-diagnostics-body">
          <dl className="turn-diagnostics-grid">
            <div>
              <dt>请求 ID</dt>
              <dd>{requestId ?? "未返回"}</dd>
            </div>
            {retrieval ? (
              <div>
                <dt>有效路径</dt>
                <dd>
                  <code>{retrieval.effective_routes.join(" / ")}</code>
                </dd>
              </div>
            ) : null}
            <div>
              <dt>请求模式</dt>
              <dd>{retrieval?.requested_mode ?? fallbackMode}</dd>
            </div>
            <div>
              <dt>重排状态</dt>
              <dd>{reranker?.status ?? "未报告"}</dd>
            </div>
          </dl>

          {retrieval?.reasons.length || reranker?.reason ? (
            <div className="turn-degradation">
              <TriangleAlert aria-hidden="true" />
              <span>
                {[...(retrieval?.reasons ?? []), reranker?.reason]
                  .filter(Boolean)
                  .join("；")}
              </span>
            </div>
          ) : null}

          {response.sources.some(
            (source) => Object.keys(source.route_scores).length,
          ) ? (
            <div className="turn-route-scores">
              <strong>来源路径分数</strong>
              {response.sources.map((source) =>
                Object.entries(source.route_scores).map(([route, score]) => (
                  <span key={`${source.chunk_id}-${route}`}>
                    {source.source_path} · {route} {score.toFixed(3)}
                  </span>
                )),
              )}
            </div>
          ) : null}

          {requestId ? (
            <div className="turn-stage-timings">
              <strong>
                <Clock3 aria-hidden="true" />
                阶段耗时
              </strong>
              {trace.isLoading ? (
                <span>正在读取阶段记录</span>
              ) : trace.error ? (
                <span>阶段记录暂时不可用</span>
              ) : trace.data?.data.stages.length ? (
                trace.data.data.stages.map((stage) => (
                  <span key={stage.name}>
                    <code>{stage.name}</code>
                    <b>{stage.duration_ms} ms</b>
                  </span>
                ))
              ) : (
                <span>没有阶段耗时记录</span>
              )}
            </div>
          ) : null}
        </div>
      ) : null}
    </details>
  )
}

type TurnProps = {
  turn: ConversationTurn
  onRetry: (turn: ConversationTurn) => void
}

function ConversationTurnView({ turn, onRetry }: TurnProps) {
  return (
    <article className="conversation-turn">
      <div className="user-message">
        <span>{turn.request.mode === "agent" ? "Agent" : "RAG"}</span>
        <p>{turn.question}</p>
      </div>

      <div className={`assistant-message ${turn.state}`}>
        <div className="assistant-message-mark" aria-hidden="true">
          <Sparkles />
        </div>
        <div className="assistant-message-content">
          {turn.state === "pending" ? (
            <div className="turn-pending" role="status">
              <LoaderCircle aria-hidden="true" className="spin" />
              正在生成回答
            </div>
          ) : turn.state === "error" ? (
            <div className="turn-error" role="alert">
              <TriangleAlert aria-hidden="true" />
              <div>
                <strong>这次查询未能完成</strong>
                <span>{turn.error}</span>
              </div>
              <button type="button" onClick={() => onRetry(turn)}>
                <RotateCcw aria-hidden="true" />
                重试
              </button>
            </div>
          ) : turn.response ? (
            <>
              <p className="assistant-answer">{turn.response.data.answer}</p>
              {turn.response.data.sources.length ? (
                <div className="answer-sources" aria-label="引用来源">
                  {turn.response.data.sources.map((source, index) => (
                    <article key={source.chunk_id}>
                      <div>
                        <strong>
                          {index + 1}. {source.source_path}
                        </strong>
                        <code>{source.score?.toFixed(3) ?? "--"}</code>
                      </div>
                      <p>{source.excerpt}</p>
                    </article>
                  ))}
                </div>
              ) : (
                <span className="answer-no-sources">没有匹配来源</span>
              )}
              <TurnDiagnostics
                fallbackMode={turn.request.retrievalMode}
                requestId={turn.response.requestId}
                response={turn.response.data}
              />
            </>
          ) : null}
        </div>
      </div>
    </article>
  )
}

export function RetrievalPage() {
  const nextTurnId = useRef(0)
  const [question, setQuestion] = useState("")
  const [mode, setMode] = useState<QueryMode>("rag")
  const [retrievalMode, setRetrievalMode] = useState<RetrievalMode>("mix")
  const [topK, setTopK] = useState(5)
  const [turns, setTurns] = useState<ConversationTurn[]>([])
  const [settingsOpen, setSettingsOpen] = useState(true)
  const [activeSessionId, setActiveSessionId] = useState<string | null>(
    () => localStorage.getItem("anyrag.activeConversationSessionId"),
  )
  const [historyOpen, setHistoryOpen] = useState(false)
  const validTopK = Number.isInteger(topK) && topK >= 1 && topK <= 50

  const conversationHistory = useQuery({
    queryKey: ["conversations"],
    queryFn: () => api.conversations(),
    enabled: historyOpen,
  })

  useEffect(() => {
    if (activeSessionId) {
      api
        .conversation(activeSessionId)
        .then(({ data }) => {
          setTurns(
            data.turns.map((turn) => ({
              id: `restored-${turn.turn_id}`,
              question: turn.question,
              request: {
                mode: (turn.mode === "agent" ? "agent" : "rag") as QueryMode,
                retrievalMode: turn.retrieval_mode as RetrievalMode,
                topK: turn.top_k,
              },
              state: "success" as const,
              response: {
                data: {
                  status: turn.status === "answered" ? "answered" : "no_match",
                  answer: turn.answer,
                  sources: JSON.parse(turn.sources_json || "[]"),
                  degraded: false,
                  retrieval: null,
                  reranker: null,
                  session_id: activeSessionId,
                  turn_id: turn.turn_id,
                },
                requestId: turn.request_id,
              },
            })),
          )
        })
        .catch(() => {
          // Stale or deleted session: clear it so the next send starts fresh.
          localStorage.removeItem("anyrag.activeConversationSessionId")
          setActiveSessionId(null)
        })
    }
    // Run only on mount / when session id first becomes available.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeSessionId])
  const ask = useMutation({
    mutationFn: async ({
      question: submittedQuestion,
      request,
      sessionId,
    }: {
      id: string
      question: string
      request: TurnRequest
      sessionId?: string | null
    }) => {
      let sessionIdToUse = sessionId ?? null
      if (!sessionIdToUse) {
        const created = await api.createConversation(submittedQuestion.slice(0, 40))
        sessionIdToUse = created.data.session_id
      }
      return {
        ...(await api.ask(
          request.mode,
          submittedQuestion,
          request.topK,
          request.retrievalMode,
          sessionIdToUse ?? undefined,
        )),
        sessionId: sessionIdToUse,
      }
    },
    onSuccess: (response, variables) => {
      if (response.sessionId && response.sessionId !== activeSessionId) {
        localStorage.setItem(
          "anyrag.activeConversationSessionId",
          response.sessionId,
        )
        setActiveSessionId(response.sessionId)
      }
      setTurns((current) =>
        current.map((turn) =>
          turn.id === variables.id
            ? {
                ...turn,
                state: "success",
                response,
                error: undefined,
              }
            : turn,
        ),
      )
    },
    onError: (error, variables) => {
      setTurns((current) =>
        current.map((turn) =>
          turn.id === variables.id
            ? {
                ...turn,
                state: "error",
                response: undefined,
                error:
                  error instanceof Error ? error.message : "请求未能完成。",
              }
            : turn,
        ),
      )
    },
  })

  function runTurn(turn: ConversationTurn) {
    setTurns((current) =>
      current.map((item) =>
        item.id === turn.id
          ? { ...item, state: "pending", response: undefined, error: undefined }
          : item,
      ),
    )
    ask.mutate({
      id: turn.id,
      question: turn.question,
      request: turn.request,
      sessionId: activeSessionId,
    })
  }

  function submit(event: FormEvent) {
    event.preventDefault()
    const submittedQuestion = question.trim()
    if (!submittedQuestion || !validTopK || ask.isPending) return

    const turn: ConversationTurn = {
      id: `turn-${++nextTurnId.current}`,
      question: submittedQuestion,
      request: { mode, retrievalMode, topK },
      state: "pending",
    }
    setTurns((current) => [...current, turn])
    setQuestion("")
    ask.mutate({
      id: turn.id,
      question: turn.question,
      request: turn.request,
      sessionId: activeSessionId,
    })
  }

  return (
    <section aria-label="检索对话" className="retrieval-workspace">
      <div className="retrieval-conversation-column">
        <div aria-live="polite" className="retrieval-chat">
          {!turns.length ? (
            <div className="retrieval-chat-empty">
              <Search aria-hidden="true" />
              <strong>请输入查询内容开始检索</strong>
              <span>回答将使用当前已索引文档，每次请求彼此独立。</span>
            </div>
          ) : (
            turns.map((turn) => (
              <ConversationTurnView
                key={turn.id}
                turn={turn}
                onRetry={runTurn}
              />
            ))
          )}
        </div>

        <form className="retrieval-input-bar" role="search" onSubmit={submit}>
          <button
            aria-label="清空当前对话"
            className="retrieval-tool-button"
            disabled={!turns.length || ask.isPending}
            type="button"
            onClick={() => setTurns([])}
          >
            <Eraser aria-hidden="true" />
            <span>清空</span>
          </button>
          <button
            aria-label="历史记录"
            className="retrieval-tool-button"
            aria-pressed={historyOpen}
            type="button"
            onClick={() => setHistoryOpen((current) => !current)}
          >
            <History aria-hidden="true" />
            <span>历史</span>
          </button>
          <label className="sr-only" htmlFor="retrieval-query">
            查询内容
          </label>
          <textarea
            id="retrieval-query"
            maxLength={4000}
            placeholder="输入一个关于已索引文档的问题"
            rows={1}
            value={question}
            onChange={(event) => setQuestion(event.target.value)}
            onKeyDown={(event) => {
              if (event.nativeEvent.isComposing) return
              if (event.key === "Enter" && !event.shiftKey) {
                event.preventDefault()
                event.currentTarget.form?.requestSubmit()
              }
            }}
          />
          <button
            aria-label="发送"
            className="retrieval-send-button"
            disabled={!question.trim() || !validTopK || ask.isPending}
            type="submit"
          >
            {ask.isPending ? (
              <LoaderCircle aria-hidden="true" className="spin" />
            ) : (
              <Send aria-hidden="true" />
            )}
            <span>发送</span>
          </button>
        </form>
      </div>

      <aside
        className={`retrieval-history-panel ${historyOpen ? "open" : "collapsed"}`}
        aria-label="会话历史"
        aria-hidden={!historyOpen}
      >
        <header>
          <div>
            <History aria-hidden="true" />
            <strong>会话历史</strong>
          </div>
          <button
            aria-label="关闭历史面板"
            type="button"
            onClick={() => setHistoryOpen(false)}
          >
            <ChevronDown aria-hidden="true" />
          </button>
        </header>
        <div className="retrieval-history-body">
          {conversationHistory.isLoading ? (
            <span>正在加载会话列表</span>
          ) : conversationHistory.error ? (
            <span>会话列表暂时不可用</span>
          ) : conversationHistory.data?.data.length ? (
            conversationHistory.data.data.map((session) => (
              <button
                key={session.session_id}
                className={`retrieval-history-item ${
                  session.session_id === activeSessionId ? "active" : ""
                }`}
                type="button"
                onClick={() => {
                  setHistoryOpen(false)
                  localStorage.setItem(
                    "anyrag.activeConversationSessionId",
                    session.session_id,
                  )
                  setActiveSessionId(session.session_id)
                }}
              >
                <strong>{session.title || "未命名会话"}</strong>
                <span>{session.last_question ?? "尚无提问"}</span>
                <small>
                  {session.turn_count} 轮 · {session.updated_at}
                </small>
              </button>
            ))
          ) : (
            <span>暂无历史会话</span>
          )}
        </div>
      </aside>

      <aside
        className={`retrieval-settings ${settingsOpen ? "open" : "collapsed"}`}
      >
        <header>
          <div>
            <Settings2 aria-hidden="true" />
            <strong>查询设置</strong>
          </div>
          <button
            aria-expanded={settingsOpen}
            aria-label={settingsOpen ? "收起查询设置" : "展开查询设置"}
            type="button"
            onClick={() => setSettingsOpen((current) => !current)}
          >
            <ChevronDown aria-hidden="true" />
          </button>
        </header>
        <div className="retrieval-settings-body">
          <fieldset>
            <legend>回答模式</legend>
            <div className="retrieval-setting-options">
              <button
                aria-pressed={mode === "rag"}
                type="button"
                onClick={() => setMode("rag")}
              >
                <Search aria-hidden="true" />
                RAG
              </button>
              <button
                aria-pressed={mode === "agent"}
                type="button"
                onClick={() => setMode("agent")}
              >
                <Bot aria-hidden="true" />
                Agent
              </button>
            </div>
          </fieldset>

          <fieldset>
            <legend>检索模式</legend>
            <div className="retrieval-route-options">
              {retrievalModes.map(([value, label, Icon]) => (
                <button
                  key={value}
                  aria-pressed={retrievalMode === value}
                  type="button"
                  onClick={() => setRetrievalMode(value)}
                >
                  <Icon aria-hidden="true" />
                  {label}
                </button>
              ))}
            </div>
          </fieldset>

          <label className="retrieval-top-k" htmlFor="retrieval-top-k">
            <span>
              返回来源 Top K<small>1–50</small>
            </span>
            <input
              aria-describedby="retrieval-top-k-note"
              aria-invalid={!validTopK}
              aria-label="返回来源 Top K"
              id="retrieval-top-k"
              max="50"
              min="1"
              step="1"
              type="number"
              value={topK}
              onChange={(event) => setTopK(Number(event.target.value))}
            />
            <small className="sr-only" id="retrieval-top-k-note">
              请输入 1 到 50 的整数
            </small>
          </label>

          <p className="retrieval-settings-note">
            每次发送都会记录到当前会话；切换页面后历史记录可恢复。
          </p>
        </div>
      </aside>
    </section>
  )
}
