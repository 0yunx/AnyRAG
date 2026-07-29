import { cleanup, render, screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { axe } from "jest-axe"
import { afterEach, describe, expect, it, vi } from "vitest"
import { api } from "../../api/client"
import { App } from "../../app/App"

describe("operations page", () => {
  afterEach(() => {
    cleanup()
    vi.restoreAllMocks()
  })

  it("loads sanitized dependency health after explicit authorization", async () => {
    vi.spyOn(api.auth, "config").mockResolvedValue({
      data: {
        auth_configured: false,
        auth_mode: "disabled",
        access_token: "guest-token",
        token_type: "bearer",
        username: "guest",
        role: "guest",
      },
      requestId: "auth-request",
    })
    const fetchMock = vi.fn().mockImplementation((path: string) =>
      Promise.resolve(
        new Response(
          JSON.stringify(
            path === "/api/admin/vector-profile"
              ? {
                  target_profile: "local-v2",
                  migration_id: null,
                  state: "NOT_STARTED",
                  reindex_job_id: null,
                  from_profile: null,
                  to_profile: null,
                  expected_counts: { chunk: 0, entity: 0, relation: 0 },
                  actual_counts: { chunk: 0, entity: 0, relation: 0 },
                  evaluation_acknowledged: false,
                  ready_to_commit: false,
                  rollback_available: false,
                  failure_code: null,
                  reindex: null,
                }
              : {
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
                },
          ),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      ),
    )
    vi.stubGlobal("fetch", fetchMock)
    const user = userEvent.setup()
    window.history.replaceState({}, "", "/admin/operations")
    const { container } = render(<App />)

    expect(
      await screen.findByRole("region", { name: "运行维护" }),
    ).toBeVisible()
    await user.type(screen.getByLabelText("管理员令牌"), "secret")
    await user.click(screen.getByRole("button", { name: /验证/ }))

    expect(await screen.findByText("remote_reranker")).toBeInTheDocument()
    expect(screen.getByText("增强依赖")).toBeInTheDocument()
    expect(await screen.findByText("未启动")).toBeInTheDocument()
    const healthCall = fetchMock.mock.calls.find(
      ([path]) => path === "/health/detail",
    )
    const [path, init] = healthCall ?? []
    const headers = new Headers(init?.headers)
    expect(path).toBe("/health/detail")
    expect(headers.get("X-Admin-Token")).toBe("secret")
    expect(headers.get("Authorization")).toBe("Bearer guest-token")
    expect((await axe(container)).violations).toEqual([])
  })
})
