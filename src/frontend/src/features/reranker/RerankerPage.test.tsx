import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, render, screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { afterEach, describe, expect, it, vi } from "vitest"
import { api } from "../../api/client"
import { RerankerPage } from "./RerankerPage"

const status = {
  status: "not_installed" as const,
  repository: "BAAI/bge-reranker-v2-m3",
  revision: "953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e",
  progress: 0,
  error_code: null,
}

function renderPage() {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false, staleTime: 5_000 },
      mutations: { retry: false },
    },
  })
  render(
    <QueryClientProvider client={queryClient}>
      <RerankerPage />
    </QueryClientProvider>,
  )
}

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

describe("local reranker consent", () => {
  it("keeps the token local and requires explicit confirmation", async () => {
    const statusCall = vi.spyOn(api.localReranker, "status").mockResolvedValue({
      data: status,
      requestId: "request-1",
    })
    const install = vi.spyOn(api.localReranker, "install").mockResolvedValue({
      data: { ...status, status: "installing", progress: 0 },
      requestId: "request-2",
    })
    vi.spyOn(api.localReranker, "cancel").mockResolvedValue({
      data: { ...status, status: "cancelled" },
      requestId: "request-3",
    })
    const user = userEvent.setup()
    renderPage()

    expect(screen.getByRole("region", { name: "本地排序器" })).toBeVisible()
    const token = screen.getByLabelText("管理员令牌")
    await user.type(token, "secret")
    await user.click(screen.getByRole("button", { name: "验证" }))
    expect(await screen.findByText("尚未安装")).toBeInTheDocument()
    expect(statusCall).toHaveBeenCalledWith("secret")

    const installButton = screen.getByRole("button", { name: "安装并校验" })
    expect(installButton).toBeDisabled()
    await user.click(screen.getByRole("checkbox"))
    await user.click(installButton)
    await waitFor(() => expect(install).toHaveBeenCalledWith("secret", true))
  })

  it("always verifies a changed token instead of reusing fresh status", async () => {
    const statusCall = vi.spyOn(api.localReranker, "status").mockResolvedValue({
      data: status,
      requestId: "request-1",
    })
    const user = userEvent.setup()
    renderPage()

    const token = screen.getByLabelText("管理员令牌")
    await user.type(token, "secret")
    await user.click(screen.getByRole("button", { name: "验证" }))
    await waitFor(() => expect(statusCall).toHaveBeenCalledWith("secret"))

    await user.clear(token)
    await user.type(token, "rotated-secret")
    await user.click(screen.getByRole("button", { name: "验证" }))

    await waitFor(() => {
      expect(statusCall).toHaveBeenCalledTimes(2)
      expect(statusCall).toHaveBeenLastCalledWith("rotated-secret")
    })
  })

  it("disables duplicate installation when the fixed model is ready", async () => {
    vi.spyOn(api.localReranker, "status").mockResolvedValue({
      data: { ...status, status: "ready", progress: 100 },
      requestId: "request-1",
    })
    const user = userEvent.setup()
    renderPage()

    const token = screen.getByLabelText("管理员令牌")
    const consent = screen.getByRole("checkbox")
    await user.type(token, "secret")
    await user.click(consent)
    await user.click(screen.getByRole("button", { name: "验证" }))

    expect(await screen.findByText("已验证并就绪")).toBeInTheDocument()
    expect(consent).toBeDisabled()
    expect(screen.getByRole("button", { name: "安装并校验" })).toBeDisabled()
  })
})
