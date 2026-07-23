import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, render, screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { afterEach, describe, expect, it, vi } from "vitest"
import { ApiError, api } from "../../api/client"
import { TracePage } from "./TracePage"

const trace = {
  trace_id: "trace-1",
  route: "rag",
  outcome: "succeeded",
  started_at: "2026-07-21T00:00:00Z",
  duration_ms: 42,
  model: "test-model",
  error_category: null,
}

function renderPage() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  })
  render(
    <QueryClientProvider client={queryClient}>
      <TracePage />
    </QueryClientProvider>,
  )
}

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

describe("trace workspace", () => {
  it("keeps loading, empty, and error states inside one named panel", async () => {
    vi.spyOn(api, "traces").mockReturnValue(new Promise(() => undefined))
    renderPage()
    expect(screen.getByRole("region", { name: "调用记录" })).toBeVisible()
    expect(screen.getByRole("status")).toHaveTextContent("正在加载调用记录")

    cleanup()
    vi.restoreAllMocks()
    vi.spyOn(api, "traces").mockRejectedValue(
      new ApiError("调用记录暂时不可用。", "traces_unavailable", 503),
    )
    renderPage()
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "调用记录暂时不可用。",
    )

    cleanup()
    vi.restoreAllMocks()
    vi.spyOn(api, "traces").mockResolvedValue({
      data: [],
      requestId: "request-1",
    })
    renderPage()
    expect(await screen.findByText("还没有调用记录")).toBeVisible()
  })

  it("opens the decoded detail in the same compact workspace", async () => {
    vi.spyOn(api, "traces").mockResolvedValue({
      data: [trace],
      requestId: "request-1",
    })
    vi.spyOn(api, "trace").mockResolvedValue({
      data: {
        ...trace,
        question: "What is indexed?",
        answer: "guide.md is indexed.",
        sources: [],
        stages: [{ name: "answer_generation", duration_ms: 31 }],
      },
      requestId: "request-2",
    })
    const user = userEvent.setup()
    renderPage()

    await user.click(await screen.findByRole("button", { name: /rag/ }))

    expect(await screen.findByText("What is indexed?")).toBeVisible()
    expect(screen.getByText("31 ms")).toBeVisible()
  })

  it("keeps cached traces visible when a refresh fails", async () => {
    const traces = vi
      .spyOn(api, "traces")
      .mockResolvedValueOnce({ data: [trace], requestId: "request-1" })
      .mockRejectedValueOnce(
        new ApiError("调用记录刷新失败。", "traces_unavailable", 503),
      )
    const user = userEvent.setup()
    renderPage()

    expect(await screen.findByRole("button", { name: /rag/ })).toBeVisible()
    await user.click(screen.getByRole("button", { name: "刷新调用记录" }))

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "调用记录刷新失败。",
    )
    expect(screen.getByRole("button", { name: /rag/ })).toBeVisible()
    expect(traces).toHaveBeenCalledTimes(2)
  })
})
