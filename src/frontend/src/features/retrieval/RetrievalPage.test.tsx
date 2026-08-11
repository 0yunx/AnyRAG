import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, fireEvent, render, screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { afterEach, describe, expect, it, vi } from "vitest"
import { api } from "../../api/client"
import { RetrievalPage } from "./RetrievalPage"

const createConversationResponse: Awaited<ReturnType<typeof api.createConversation>> = {
  requestId: "request-1",
  data: {
    session_id: "session-1",
    workspace_id: "default",
    title: "索引如何工作",
    created_at: "2026-08-12T00:00:00+00:00",
    updated_at: "2026-08-12T00:00:00+00:00",
    turns: [],
  },
}

const answerResponse: Awaited<ReturnType<typeof api.ask>> & {
  sessionId: string | null
} = {
  requestId: "request-1",
  data: {
    status: "answered",
    answer: "索引会把文档切分并写入向量库。",
    sources: [
      {
        document_id: "doc-1",
        chunk_id: "chunk-1",
        source_path: "guide.md",
        score: 0.912,
        excerpt: "Indexing stores document chunks.",
        retrieval_paths: ["relation"],
        matched_logical_ids: [],
        route_scores: { relation: 0.912 },
      },
    ],
    degraded: false,
    retrieval: {
      requested_mode: "relation",
      effective_routes: ["relation"],
      degraded: false,
      reasons: [],
    },
    reranker: { status: "remote", degraded: false, reason: null },
    session_id: "session-1",
    turn_id: "turn-1",
  },
  sessionId: "session-1",
}

function renderPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  render(
    <QueryClientProvider client={client}>
      <RetrievalPage />
    </QueryClientProvider>,
  )
}

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

describe("RetrievalPage", () => {
  it("shows the empty conversation and an enabled history button", () => {
    renderPage()

    expect(screen.getByText("请输入查询内容开始检索")).toBeVisible()
    expect(screen.getByRole("button", { name: "历史记录" })).toBeEnabled()
    expect(screen.getByRole("button", { name: "发送" })).toBeDisabled()
  })

  it("does not submit while an input method composition is active", async () => {
    vi.spyOn(api, "createConversation").mockResolvedValue(createConversationResponse)
    const ask = vi.spyOn(api, "ask").mockResolvedValue(answerResponse)
    const user = userEvent.setup()
    renderPage()

    const input = screen.getByLabelText("查询内容")
    await user.type(input, "索引如何工作")
    fireEvent.keyDown(input, {
      key: "Enter",
      code: "Enter",
      isComposing: true,
    })

    expect(input).toHaveValue("索引如何工作")
    expect(ask).not.toHaveBeenCalled()
  })

  it("sends captured settings and renders real answer diagnostics", async () => {
    vi.spyOn(api, "createConversation").mockResolvedValue(createConversationResponse)
    vi.spyOn(api, "ask").mockResolvedValue(answerResponse)
    vi.spyOn(api, "trace").mockResolvedValue({
      requestId: "request-1",
      data: {
        trace_id: "request-1",
        route: "/agent/chat",
        outcome: "succeeded",
        started_at: "2026-07-21T00:00:00+00:00",
        duration_ms: 25,
        model: "test-model",
        question: "索引如何工作？",
        answer: answerResponse.data.answer,
        sources: [],
        stages: [{ name: "retrieval", duration_ms: 12 }],
        error_category: null,
      },
    })
    const user = userEvent.setup()
    renderPage()

    await user.click(screen.getByRole("button", { name: "Agent" }))
    await user.click(screen.getByRole("button", { name: "关系" }))
    const topK = screen.getByRole("spinbutton", { name: "返回来源 Top K" })
    await user.clear(topK)
    await user.type(topK, "7")
    await user.type(screen.getByLabelText("查询内容"), "索引如何工作？")
    await user.click(screen.getByRole("button", { name: "发送" }))

    expect(api.ask).toHaveBeenCalledWith(
      "agent",
      "索引如何工作？",
      7,
      "relation",
      "session-1",
    )
    expect(await screen.findByText(answerResponse.data.answer)).toBeVisible()
    expect(screen.getByText("guide.md", { exact: false })).toBeVisible()

    await user.click(screen.getByText("查看诊断"))
    expect(await screen.findByText("retrieval")).toBeVisible()
    expect(screen.getByText("12 ms")).toBeVisible()
  })

  it("does not infer an effective route when the response omits diagnostics", async () => {
    vi.spyOn(api, "createConversation").mockResolvedValue(createConversationResponse)
    vi.spyOn(api, "ask").mockResolvedValue({
      ...answerResponse,
      data: { ...answerResponse.data, retrieval: null },
    })
    const user = userEvent.setup()
    renderPage()

    await user.type(screen.getByLabelText("查询内容"), "索引如何工作？")
    await user.click(screen.getByRole("button", { name: "发送" }))
    await screen.findByText(answerResponse.data.answer)
    await user.click(screen.getByText("查看诊断"))

    expect(screen.queryByText("有效路径")).not.toBeInTheDocument()
    expect(screen.getByText("请求模式")).toBeVisible()
  })

  it("keeps the question beside an inline error and retries captured settings", async () => {
    vi.spyOn(api, "createConversation").mockResolvedValue(createConversationResponse)
    vi.spyOn(api, "ask")
      .mockRejectedValueOnce(new Error("服务暂时不可用"))
      .mockResolvedValueOnce(answerResponse)
    const user = userEvent.setup()
    renderPage()

    await user.type(screen.getByLabelText("查询内容"), "为什么失败？")
    await user.click(screen.getByRole("button", { name: "发送" }))

    expect(await screen.findByText("为什么失败？")).toBeVisible()
    expect(screen.getByText("服务暂时不可用")).toBeVisible()
    await user.click(screen.getByRole("button", { name: "重试" }))

    expect(await screen.findByText(answerResponse.data.answer)).toBeVisible()
    expect(api.ask).toHaveBeenNthCalledWith(1, "rag", "为什么失败？", 5, "mix", "session-1")
    expect(api.ask).toHaveBeenNthCalledWith(2, "rag", "为什么失败？", 5, "mix", "session-1")
  })

  it("clears in-memory turns but persists the active conversation session", async () => {
    vi.spyOn(api, "createConversation").mockResolvedValue(createConversationResponse)
    vi.spyOn(api, "ask").mockResolvedValue(answerResponse)
    const storageWrite = vi.spyOn(Storage.prototype, "setItem")
    const user = userEvent.setup()
    renderPage()

    await user.type(screen.getByLabelText("查询内容"), "索引如何工作？")
    await user.click(screen.getByRole("button", { name: "发送" }))
    expect(await screen.findByText(answerResponse.data.answer)).toBeVisible()
    expect(storageWrite).toHaveBeenCalledWith(
      "anyrag.activeConversationSessionId",
      "session-1",
    )

    await user.click(screen.getByRole("button", { name: "清空当前对话" }))
    expect(
      screen.queryByText(answerResponse.data.answer),
    ).not.toBeInTheDocument()
    expect(screen.getByText("请输入查询内容开始检索")).toBeVisible()
  })
})
