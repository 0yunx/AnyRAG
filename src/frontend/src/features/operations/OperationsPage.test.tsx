import { cleanup, render, screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { axe } from "jest-axe"
import { afterEach, describe, expect, it, vi } from "vitest"
import { App } from "../../app/App"

describe("operations page", () => {
  afterEach(() => {
    cleanup()
    vi.restoreAllMocks()
  })

  it("loads sanitized dependency health after explicit authorization", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          status: "degraded",
          ready: true,
          checked_at: "2026-07-19T00:00:00+00:00",
          failures: ["remote_reranker:provider_unavailable"],
          checks: {
            sqlite: {
              status: "ok",
              required: true,
              latency_ms: 2,
              error_code: null,
              message: null,
              last_success: "2026-07-19T00:00:00+00:00",
            },
            remote_reranker: {
              status: "unavailable",
              required: false,
              latency_ms: 4,
              error_code: "provider_unavailable",
              message: "Optional dependency is unavailable.",
              last_success: null,
            },
          },
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    )
    vi.stubGlobal("fetch", fetchMock)
    const user = userEvent.setup()
    window.history.replaceState({}, "", "/admin/operations")
    const { container } = render(<App />)

    expect(screen.getByRole("region", { name: "运行维护" })).toBeVisible()
    await user.type(screen.getByLabelText("管理员令牌"), "secret")
    await user.click(screen.getByRole("button", { name: /验证/ }))

    expect(await screen.findByText("remote_reranker")).toBeInTheDocument()
    expect(screen.getByText("增强依赖")).toBeInTheDocument()
    expect(fetchMock).toHaveBeenCalledWith(
      "/health/detail",
      expect.objectContaining({ headers: { "X-Admin-Token": "secret" } }),
    )
    expect((await axe(container)).violations).toEqual([])
  })
})
